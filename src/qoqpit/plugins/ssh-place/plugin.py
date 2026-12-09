"""Computers reached over SSH: aliases in the person's SSH configuration, or an address with
its user, port and key file, kept in the plugin's setting and added from the page's New
place form, which this plugin supplies."""

import asyncio
import json
import re
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, StringConstraints, TypeAdapter, ValidationError

from qoqpit.plugin_api import (
    LIFECYCLE_PROVIDERS,
    PLACES,
    SSH_OPTIONS,
    ApiModel,
    Deletion,
    FormField,
    ItemField,
    LifecycleError,
    MachineDescription,
    PlaceAbout,
    PlaceForm,
    Plugin,
    ProviderInfo,
    Setting,
    SettingList,
    SshEndpoint,
    SshPlace,
    ssh_worker,
)

HOSTS = Setting(
    name="hosts",
    value_type=str,
    default="[]",
    label="SSH places",
    description="The computers you reach over SSH; New place adds to them, and a change here "
    "applies at once.",
    items=SettingList(
        item="place",
        fields=(
            ItemField(name="name", label="Name", example="Build box"),
            ItemField(name="id", label="ID", example="build-box"),
            ItemField(name="host", label="SSH alias", example="build-box"),
            ItemField(name="user", label="User", optional=True, example="dev"),
            ItemField(name="port", label="Port", number=True, optional=True, example="22"),
            ItemField(name="key", label="Key file", optional=True, example="~/.ssh/id_ed25519"),
            ItemField(name="folder", label="Folder", optional=True, example="~/work"),
        ),
        place="ssh-{id}",
    ),
)
NAME = r"^[^\n\r]*\S[^\n\r]*$"
WORD = r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*"
HOST = rf"^{WORD}$"
ADDRESS = re.compile(rf"(?:({WORD})@)?({WORD})(?::(\d+))?")
FORM = PlaceForm(
    kind="SSH",
    summary="A computer you reach",
    icon="remote",
    fields=[
        FormField(key="name", label="Name", required=True, placeholder="Build box"),
        FormField(
            key="address",
            label="Address",
            required=True,
            placeholder="user@host or an alias",
            help="An alias from your SSH configuration, or user@host with :port if not 22.",
        ),
        FormField(
            key="key",
            label="Key file",
            placeholder="~/.ssh/id_ed25519",
            help="Empty: your SSH configuration and agent sign in.",
        ),
    ],
)
FORGET = Deletion(
    action="Remove place",
    effect="Qoqpit forgets this computer. Nothing on the computer is deleted.",
)


class Host(ApiModel):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
    name: Annotated[str, StringConstraints(pattern=NAME, max_length=200)]
    host: Annotated[str, StringConstraints(pattern=HOST)]
    user: Annotated[str, StringConstraints(pattern=HOST)] | None = None
    port: Annotated[int, Field(ge=1, le=65535)] | None = None
    key: Annotated[str, StringConstraints(pattern=r"^[^\n\r]+$")] | None = None
    """A private key file on the kernel's computer; None leaves signing in to the
    person's SSH configuration and agent."""
    folder: str | None = None

    def command(self) -> tuple[str, ...]:
        port = ("-p", str(self.port)) if self.port else ()
        user = ("-l", self.user) if self.user else ()
        key = ("-i", str(Path(self.key).expanduser()), "-oIdentitiesOnly=yes") if self.key else ()
        return ("ssh", *SSH_OPTIONS, *port, *user, *key, "--", self.host)

    def address(self) -> str:
        user = f"{self.user}@" if self.user else ""
        return f"{user}{self.host}{f':{self.port}' if self.port else ''}"


HOST_LIST = TypeAdapter(list[Host])


def read_hosts(value: str) -> list[Host]:
    hosts = HOST_LIST.validate_json(value)
    if len({host.id for host in hosts}) != len(hosts):
        raise ValueError("SSH place IDs must be unique")
    return hosts


def new_id(name: str, taken: set[str]) -> str:
    """A place ID from its name, unique among `taken`."""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "computer"
    base = base if base[0].isalpha() else f"c-{base}"
    id, number = base, 2
    while id in taken:
        id, number = f"{base}-{number}", number + 1
    return id


def host_of(description: MachineDescription, taken: set[str]) -> Host:
    """The host the New place form describes, or why it cannot be one."""
    options: dict[str, Any] = description.options
    address = ADDRESS.fullmatch(str(options.get("address", "")).strip())
    if address is None:
        raise LifecycleError("Give an alias, a host, or user@host with :port if not 22.")
    user, host, port = address.groups()
    key = str(options.get("key") or "").strip() or None
    if key is not None and not Path(key).expanduser().is_file():
        raise LifecycleError(f"There is no key file at {key} on the kernel's computer.")
    try:
        return Host(
            id=new_id(description.name, taken),
            name=description.name,
            host=host,
            user=user,
            port=int(port) if port else None,
            key=key,
        )
    except ValidationError:
        raise LifecycleError("The port is a number from 1 to 65535.") from None


class HostPlace(SshPlace):
    def __init__(self, provider: "Provider", host: Host, machine: str) -> None:
        key = f"{machine}:{host.id}:{host.host}"
        endpoint = SshEndpoint(f"ssh-{host.id}", host.name, key, host.command(), host.folder)
        super().__init__(endpoint, provider.worker, provider.plugin.place_changed)
        self.provider, self.host = provider, host

    @property
    def about(self) -> PlaceAbout:
        folder = f" · {self.host.folder}" if self.host.folder else ""
        detail = f"ssh {self.host.address()}{folder}"
        return PlaceAbout(kind="SSH", icon="remote", detail=detail, delete=FORGET)

    async def remove(self) -> None:
        await self.provider.forget(self)


class Provider:
    id = "ssh-place"
    info = ProviderInfo(id=id, name="SSH", account=None, form=FORM)

    def __init__(self, plugin: Plugin, setting: Setting[str]) -> None:
        self.plugin, self.setting = plugin, setting
        self.machine: str | None = None
        """This computer's identity in the places' keys, read with the first place, so that
        a kernel without SSH places writes nothing of the plugin's."""
        self.worker = b""
        self.places: dict[str, HostPlace] = {}
        self.lock = asyncio.Lock()
        self.closed = False
        self.changes: set[asyncio.Task[None]] = set()

    async def add(self, host: Host) -> HostPlace:
        if not self.worker:
            self.worker = await ssh_worker()
        if self.machine is None:
            self.machine = await self.plugin.store.machine_id()
        if self.closed:
            raise LifecycleError("SSH places are being set up again; try once more.")
        place = HostPlace(self, host, self.machine)
        self.plugin.contribute(PLACES, place)
        self.plugin.on_close(place.close)
        self.places[host.id] = place
        return place

    async def keep(self, hosts: list[Host]) -> None:
        value = json.dumps(HOST_LIST.dump_python(hosts, mode="json", exclude_none=True))
        await self.plugin.call(
            "kernel.settings.set", {"key": f"{self.plugin.id}.{self.setting.name}", "value": value}
        )

    async def create(self, description: MachineDescription) -> HostPlace:
        async with self.lock:
            hosts = read_hosts(self.plugin.value(self.setting))
            host = host_of(description, {each.id for each in hosts} | set(self.places))
            await self.keep([*hosts, host])
            return await self.add(host)

    async def forget(self, place: HostPlace) -> None:
        async with self.lock:
            hosts = read_hosts(self.plugin.value(self.setting))
            await self.keep([each for each in hosts if each.id != place.host.id])
            await self.drop(place)

    async def drop(self, place: HostPlace) -> None:
        if self.places.pop(place.host.id, None) is not None:
            self.plugin.uncontribute(PLACES, place)
        await place.close()

    def changed(self, _value: str, _device: str | None) -> None:
        """Apply a change of the list at once, in a task of its own."""
        task = asyncio.get_running_loop().create_task(self.follow())
        self.changes.add(task)
        task.add_done_callback(self.changes.discard)

    async def follow(self) -> None:
        """Make the places what the list holds: a place whose entry went or changed goes,
        and an entry without a place gets one; the others are left as they are."""
        async with self.lock:
            try:
                wanted = {host.id: host for host in read_hosts(self.plugin.value(self.setting))}
            except ValueError:
                return
            for id, place in list(self.places.items()):
                if wanted.get(id) != place.host and not self.closed:
                    await self.drop(place)
            for id, host in wanted.items():
                if id not in self.places and not self.closed:
                    with suppress(LifecycleError):
                        await self.add(host)

    async def close(self) -> None:
        self.closed = True


async def setup(plugin: Plugin) -> None:
    setting = plugin.setting(HOSTS)
    hosts = read_hosts(plugin.value(setting))
    provider = Provider(plugin, setting)
    plugin.on_close(provider.close)
    plugin.watch(setting, provider.changed)
    plugin.contribute(LIFECYCLE_PROVIDERS, provider)
    for host in hosts:
        await provider.add(host)

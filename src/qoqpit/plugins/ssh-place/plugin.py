"""Computers reached through aliases in the person's SSH configuration."""

from typing import Annotated

from pydantic import StringConstraints, TypeAdapter

from qoqpit.plugin_api import (
    PLACES,
    SSH_OPTIONS,
    ApiModel,
    ItemField,
    Plugin,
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
    description="Applies on restart or after disabling and enabling SSH places.",
    items=SettingList(
        item="place",
        fields=(
            ItemField(name="name", label="Name", example="Build box"),
            ItemField(name="id", label="ID", example="build-box"),
            ItemField(name="host", label="SSH alias", example="build-box"),
            ItemField(name="folder", label="Folder", optional=True, example="~/work"),
        ),
        place="ssh-{id}",
    ),
)


class Host(ApiModel):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
    name: Annotated[str, StringConstraints(pattern=r"^[^\n\r]*\S[^\n\r]*$", max_length=200)]
    host: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$")]
    folder: str | None = None


async def setup(plugin: Plugin) -> None:
    setting = plugin.setting(HOSTS)
    hosts = TypeAdapter(list[Host]).validate_json(plugin.value(setting))
    if len({host.id for host in hosts}) != len(hosts):
        raise ValueError("SSH place IDs must be unique")
    if not hosts:
        return
    source = await ssh_worker()
    key = await plugin.store.machine_id()
    for host in hosts:
        endpoint = SshEndpoint(
            f"ssh-{host.id}",
            host.name,
            f"{key}:{host.id}:{host.host}",
            ("ssh", *SSH_OPTIONS, "--", host.host),
            host.folder,
        )
        place = SshPlace(endpoint, source, plugin.place_changed)
        plugin.contribute(PLACES, place)
        plugin.on_close(place.close)

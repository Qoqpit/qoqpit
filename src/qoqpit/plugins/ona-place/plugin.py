"""Ona's control plane, with the shared SSH worker on running environments."""

import asyncio
import re
import runpy
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import anyio
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from qoqpit.plugin_api import (
    LIFECYCLE_PROVIDERS,
    PLACES,
    Action,
    LifecycleError,
    MachineDescription,
    MachineState,
    Phase,
    PlaceState,
    PlaceUnreachableError,
    Plugin,
    PluginStore,
    ProviderInfo,
    SshEndpoint,
    SshPlace,
    SshPreparation,
    ssh_worker,
)

Configure = Callable[
    [Plugin], tuple[tuple[str, ...], dict[str, str], str | None, bool, int, int] | None
]
configuration = runpy.run_path(str(Path(__file__).with_name("configure.py")))
configure = cast("Configure", configuration["configure"])
ID = cast("str", configuration["ID"])
create_arguments = cast(
    "Callable[[Mapping[str, object]], list[str]]", configuration["create_arguments"]
)
refusals = runpy.run_path(str(Path(__file__).with_name("create_refusal.py")))
create_refusal = cast("Callable[[Path, str, int], LifecycleError]", refusals["create_refusal"])
limit_error = cast("Callable[[str, int, int], LifecycleError]", refusals["limit_error"])
created = runpy.run_path(str(Path(__file__).with_name("created.py")))
accepted_id = cast("Callable[[str, str], str]", created["accepted_id"])
keep_created = cast(
    "Callable[[PluginStore, tuple[str, str, str], str], Awaitable[None]]", created["keep_created"]
)
has_proof = cast(
    "Callable[[PluginStore, tuple[str, str, str], str], Awaitable[bool]]", created["has_proof"]
)
prepare = cast(
    "Callable[[Callable[[str], None]], SshPreparation]",
    runpy.run_path(str(Path(__file__).with_name("prepare.py")))["preparation"],
)
read_phase = cast(
    "Callable[[str, str, list[str]], Phase]",
    runpy.run_path(str(Path(__file__).with_name("phase.py")))["phase"],
)
POLL = 10
CLI_TIMEOUT = 30
SETTLE = timedelta(minutes=2)
GOALS = {"start": "RUNNING", "stop": "STOPPED", "delete": "DELETED"}
REQUESTED: dict[Action, Phase] = {"start": "starting", "stop": "stopping", "delete": "deleting"}


class OnaModel(BaseModel):
    model_config = ConfigDict(extra="ignore", loc_by_alias=False)


class Identity(OnaModel):
    name: str
    id: str
    org: str
    organization: str = Field(alias="organizationId")
    host: str

    @property
    def key(self) -> tuple[str, str, str]:
        return self.host, self.organization, self.id


class Metadata(OnaModel):
    name: str = ""
    created: datetime | None = Field(default=None, alias="createdAt")
    started: datetime | None = Field(default=None, alias="lastStartedAt")


class Status(OnaModel):
    phase: str
    failure: list[str] = Field(default_factory=list, alias="failureMessage")


class Spec(OnaModel):
    desired: str = Field(default="", alias="desiredPhase")


class Environment(OnaModel):
    id: str = Field(pattern=f"^{ID}$")
    metadata: Metadata = Field(default_factory=Metadata)
    status: Status
    spec: Spec = Field(default_factory=Spec)

    @property
    def observed(self) -> str:
        return self.status.phase.removeprefix("ENVIRONMENT_PHASE_")

    @property
    def desired(self) -> str:
        return self.spec.desired.removeprefix("ENVIRONMENT_PHASE_")

    def phase(self) -> Phase:
        return read_phase(self.desired, self.observed, self.status.failure)


class OnaCommandError(LifecycleError):
    def __init__(self, action: str, stderr: str) -> None:
        super().__init__(
            f"Ona could not {action}. Verify the dedicated Ona configuration and permissions."
        )
        self.missing = bool(
            re.search(r"\bnot_found:\s*environment not found\b", stderr, re.IGNORECASE)
        )
        self.quota = re.search(
            r"(running|concurrent|total|maximum number of).*?\((\d+)\s*/\s*(\d+)\)",
            stderr,
            re.IGNORECASE | re.DOTALL,
        )


@dataclass(frozen=True)
class Ona:
    base: tuple[str, ...]
    data: Path
    environment: Mapping[str, str]

    async def run(self, args: Sequence[str], action: str, *, logs: bool = False) -> str:
        try:
            with anyio.fail_after(CLI_TIMEOUT + 5):
                result = await anyio.run_process(
                    [*self.base, "--timeout", f"{CLI_TIMEOUT}s", *args],
                    env=self.environment,
                    check=False,
                )
        except TimeoutError:
            raise LifecycleError(
                f"Ona timed out trying to {action}. Check the inventory before retrying."
            ) from None
        except OSError:
            raise LifecycleError("the Ona CLI could not be opened") from None
        stdout, stderr = (pipe.decode(errors="replace") for pipe in (result.stdout, result.stderr))
        if result.returncode:
            if tuple(args[:2]) == ("environment", "create"):
                raise await anyio.to_thread.run_sync(
                    create_refusal, self.data, stderr, result.returncode
                )
            raise OnaCommandError(action, stderr)
        return stdout + "\n" + stderr if logs else stdout

    async def identity(self) -> Identity:
        try:
            identities = TypeAdapter(list[Identity]).validate_json(
                await self.run(("whoami", "-o", "json"), "read its account")
            )
            (identity,) = identities
        except ValueError:
            raise LifecycleError("Ona did not identify one account and organization") from None
        return identity

    async def environments(self) -> list[Environment]:
        result = await self.run(("environment", "list", "-o", "json"), "list environments")
        try:
            return TypeAdapter(list[Environment]).validate_json(result)
        except ValidationError:
            raise LifecycleError("Ona returned an invalid environment list") from None

    async def environment_by_id(self, id: str) -> Environment | None:
        try:
            result = await self.run(
                ("environment", "get", id, "-o", "json"), "read the environment"
            )
            (entry,) = TypeAdapter(list[Environment]).validate_json(result)
        except OnaCommandError as error:
            if error.missing:
                return None
            raise
        except ValueError:
            raise LifecycleError("Ona returned invalid environment details") from None
        if entry.id != id:
            raise LifecycleError("Ona returned a different environment ID")
        return entry

    def ssh(self, id: str) -> tuple[str, ...]:
        return (
            *self.base,
            "environment",
            "ssh",
            id,
            "--start=false",
            "--ona-config-dir",
            str(self.data / "ssh"),
            "--global-config-path",
            str(self.data / "ssh-config"),
            "--",
            "-T",
            "-oBatchMode=yes",
            "-oForwardAgent=no",
            "-oForwardX11=no",
            "-oEscapeChar=none",
            "-oControlMaster=no",
            "-oControlPath=none",
            "-oConnectTimeout=15",
            "-oServerAliveInterval=5",
            "-oServerAliveCountMax=3",
        )


@dataclass(frozen=True)
class Pending:
    action: Action
    since: datetime

    def keeps(self, env: Environment) -> bool:
        goal = GOALS[self.action]
        return goal not in (env.desired, env.observed) and datetime.now(UTC) - self.since < SETTLE


class Machine(SshPlace):
    def __init__(self, provider: "Provider", id: str, name: str, initial: MachineState) -> None:
        self.provider, self.environment_id, self.machine = provider, id, initial
        endpoint = SshEndpoint(
            f"ona-{id}",
            name,
            f"{provider.key}:{id}",
            provider.cli.ssh(id),
            environment=provider.cli.environment,
            private_errors=True,
            connect_timeout=20.0,
        )
        self.pending: Pending | None = None
        self.preparation_failure: str | None = None
        self.seen = False
        self.observed = "CREATING"
        super().__init__(endpoint, provider.worker, provider.plugin.place_changed)

    async def update(self, phase: Phase, since: datetime) -> None:
        if phase != self.machine.phase:
            self.machine = self.machine.model_copy(update={"phase": phase, "since": since})
            self.provider.plugin.phase_changed(self)
            if phase != "running":
                self._report(PlaceState(reachable=False, reason=f"the machine is {phase}"))
                await self.disconnect()

    def check_connection(self) -> None:
        if self.machine.phase != "running":
            raise PlaceUnreachableError(f"the machine is {self.machine.phase}")
        if self.provider.failure:
            raise PlaceUnreachableError(self.provider.failure)
        if self.preparation_failure is not None:
            raise PlaceUnreachableError(self.preparation_failure)

    async def prepare_connection(self) -> SshPreparation | None:
        provider = self.provider
        if self.machine.protected or provider.account is None:
            return None
        account = provider.account.key
        if not await has_proof(provider.plugin.store, account, self.environment_id):
            return None
        with suppress(LifecycleError):
            if (await provider.cli.identity()).key == account:
                return prepare(self.refuse_preparation)
        return None

    def refuse_preparation(self, reason: str) -> None:
        self.preparation_failure = reason

    def allow_preparation(self) -> None:
        if self.preparation_failure is not None:
            self.preparation_failure = None
            self.failed_until = 0.0

    async def state(self) -> PlaceState:
        try:
            self.check_connection()
        except PlaceUnreachableError as error:
            return PlaceState(reachable=False, reason=str(error))
        return await super().state()

    async def change(self, action: Action) -> None:
        await self.provider.change(self, action)


@dataclass
class Limits:
    running: int
    total: int

    def check(self, machines: Sequence[Machine], *, creating: bool) -> None:
        existing = [m for m in machines if m.machine.phase != "gone"]
        running = sum(
            m.machine.phase in ("starting", "running", "stopping")
            or (m.machine.phase == "deleting" and m.observed != "STOPPED")
            for m in existing
        )
        if creating and self.total and len(existing) >= self.total:
            raise limit_error("total", len(existing), self.total)
        if self.running and running >= self.running:
            raise limit_error("running", running, self.running)

    def rejected(self, error: OnaCommandError) -> LifecycleError:
        if error.quota is None:
            return error
        name, count, limit = error.quota.groups()
        kind = (
            "running"
            if name.lower() in ("running", "concurrent") or "running" in error.quota[0].lower()
            else "total"
        )
        setattr(self, kind, int(limit))
        return limit_error(kind, int(count), int(limit))

    def remember(self, error: LifecycleError) -> None:
        kind, limit = error.details.get("kind"), error.details.get("limit")
        if isinstance(kind, str) and kind in ("running", "total") and isinstance(limit, int):
            setattr(self, kind, limit)


@dataclass(frozen=True)
class Connection:
    cli: Ona
    worker: bytes
    key: str
    own: str | None
    own_unknown: bool


class Provider:
    id = "ona-place"

    def __init__(self, plugin: Plugin, connection: Connection, limits: Limits) -> None:
        self.plugin = plugin
        self.cli, self.worker, self.key = connection.cli, connection.worker, connection.key
        self.own, self.own_unknown = connection.own, connection.own_unknown
        self.limits = limits
        self.lock = asyncio.Lock()
        self.machines: dict[str, Machine] = {}
        self.account: Identity | None = None
        self.failure: str | None = None
        self.monitor: asyncio.Task[None] | None = None
        self.closed = False

    @property
    def info(self) -> ProviderInfo:
        account = self.account
        return ProviderInfo(
            id=self.id,
            name="Ona",
            account=None if account is None else f"{account.name} ({account.org}, {account.id})",
            reason=self.failure,
        )

    def add(self, id: str, name: str, phase: Phase, since: datetime) -> Machine:
        state = MachineState(phase=phase, since=since, protected=self.own_unknown or id == self.own)
        machine = Machine(self, id, name, state)
        self.plugin.contribute(PLACES, machine)
        self.machines[id] = machine
        self.plugin.phase_changed(machine)
        return machine

    async def update(self, env: Environment) -> None:
        phase, moment = env.phase(), datetime.now(UTC)
        machine = self.machines.get(env.id)
        if machine is None:
            since = (env.metadata.started or env.metadata.created) if phase == "starting" else None
            machine = self.add(env.id, env.metadata.name or env.id, phase, since or moment)
        machine.seen, machine.observed = True, env.observed
        if machine.pending is None or not machine.pending.keeps(env):
            machine.pending = None
            await machine.update(phase, moment)

    async def inventory(self) -> list[Environment]:
        account = await self.cli.identity()
        if self.account is not None and self.account.key != account.key:
            raise LifecycleError("the dedicated Ona account changed. Check it and restart Qoqpit.")
        self.account = account
        return await self.cli.environments()

    async def refresh(self) -> None:
        if self.closed:
            raise LifecycleError("the Ona place provider is closed")
        try:
            entries = await self.inventory()
        except LifecycleError as error:
            self.failure = str(error)
            raise
        self.failure = None
        listed = {entry.id for entry in entries}
        for entry in entries:
            await self.update(entry)
        for id, machine in list(self.machines.items()):
            if id in listed or machine.machine.phase == "gone":
                continue
            detail = await self.cli.environment_by_id(id)
            if detail is not None:
                await self.update(detail)
            elif machine.seen or machine.machine.phase == "deleting":
                await machine.update("gone", datetime.now(UTC))

    async def create(self, description: MachineDescription) -> Machine:
        options = create_arguments(description.options)
        async with self.lock:
            await self.refresh()
            self.limits.check(list(self.machines.values()), creating=True)
            name_option = f"--name={description.name}"
            args = ("environment", "create", *options, name_option, "--dont-wait")
            with anyio.CancelScope(shield=True):
                try:
                    output = await self.cli.run(args, "create the environment", logs=True)
                except LifecycleError as error:
                    error.details.setdefault("cliExitStatus", None)
                    self.limits.remember(error)
                    raise
                id = accepted_id(output, ID)
                if self.account is not None:
                    await keep_created(self.plugin.store, self.account.key, id)
                moment = datetime.now(UTC)
                machine = self.add(id, description.name, "starting", moment)
                machine.pending = Pending("start", moment)
            return machine

    async def change(self, machine: Machine, action: Action) -> None:
        async with self.lock:
            await self.refresh()
            phase = machine.machine.phase
            if action != "start" and machine.machine.protected:
                raise LifecycleError("this machine may be running the kernel")
            if phase == REQUESTED[action] or (phase, action) in (
                ("running", "start"),
                ("stopped", "stop"),
                ("gone", "delete"),
            ):
                return
            if phase in ("deleting", "gone"):
                raise LifecycleError(f"the machine is {phase}")
            if action == "start":
                self.limits.check(list(self.machines.values()), creating=False)
            with anyio.CancelScope(shield=True):
                try:
                    await self.cli.run(
                        ("environment", action, machine.environment_id, "--dont-wait"),
                        f"{action} the environment",
                    )
                except OnaCommandError as error:
                    raise self.limits.rejected(error) from None
                moment = datetime.now(UTC)
                machine.pending = Pending(action, moment)
                await machine.update(REQUESTED[action], moment)
                machine.allow_preparation()

    async def watch(self) -> None:
        while True:
            await asyncio.sleep(POLL)
            async with self.lock:
                with suppress(LifecycleError):
                    await self.refresh()

    async def close(self) -> None:
        self.closed = True
        if self.monitor is not None:
            self.monitor.cancel()
            await asyncio.gather(self.monitor, return_exceptions=True)
        async with self.lock, asyncio.TaskGroup() as tasks:
            for machine in self.machines.values():
                tasks.create_task(machine.close())


async def setup(plugin: Plugin) -> None:
    found = await anyio.to_thread.run_sync(configure, plugin)
    if found is None or plugin.data is None:
        return
    base, environment, own, unknown, running, total = found
    cli = Ona(base, plugin.data, environment)
    worker = await ssh_worker()
    key = await plugin.store.machine_id()
    provider = Provider(plugin, Connection(cli, worker, key, own, unknown), Limits(running, total))
    plugin.contribute(LIFECYCLE_PROVIDERS, provider)
    plugin.on_close(provider.close)
    with suppress(LifecycleError):
        await provider.refresh()
    provider.monitor = asyncio.create_task(provider.watch())

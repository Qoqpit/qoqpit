"""Ona's control plane, with the shared SSH worker on running environments."""

from __future__ import annotations

import asyncio
import runpy
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

import anyio

from qoqpit.plugin_api import (
    LIFECYCLE_PROVIDERS,
    PLACES,
    PROBLEMS,
    Action,
    Deletion,
    FormField,
    LifecycleError,
    MachineDescription,
    MachineState,
    Phase,
    PlaceAbout,
    PlaceForm,
    PlaceState,
    PlaceUnreachableError,
    Plugin,
    PluginStore,
    ProviderInfo,
    Setting,
    SshEndpoint,
    SshPlace,
    SshPreparation,
    ssh_worker,
)

if TYPE_CHECKING:
    from client import Environment, Identity, Ona, OnaCommandError
    from keep import KEEP, LET_GO, Keeper, kernel_setting, on_ona
else:
    client = runpy.run_path(str(Path(__file__).with_name("client.py")))
    Ona, OnaCommandError = client["Ona"], client["OnaCommandError"]
    keeping = runpy.run_path(str(Path(__file__).with_name("keep.py")))
    KEEP, LET_GO, Keeper = keeping["KEEP"], keeping["LET_GO"], keeping["Keeper"]
    kernel_setting, on_ona = keeping["kernel_setting"], keeping["on_ona"]

Configure = Callable[
    [str, str, str], tuple[tuple[str, ...], dict[str, str], str | None, bool] | None
]
configuration = runpy.run_path(str(Path(__file__).with_name("configure.py")))
configure = cast("Configure", configuration["configure"])
ID = cast("str", configuration["ID"])
manual_setting = cast("Setting[str]", configuration["MANUAL"])
read_manual = cast("Callable[[str], set[str]]", configuration["manual_ids"])
create_arguments = cast(
    "Callable[[Mapping[str, object]], list[str]]", configuration["create_arguments"]
)
refusals = runpy.run_path(str(Path(__file__).with_name("create_refusal.py")))
create_refusal = cast("Callable[[Path, str, int], LifecycleError]", refusals["create_refusal"])
limits_for = cast("Callable[[int, int], Limits]", refusals["Limits"])
commands = runpy.run_path(str(Path(__file__).with_name("commands.py")))
ssh_command = cast("Callable[[tuple[str, ...], Path, str], tuple[str, ...]]", commands["ssh"])
Account = runpy.run_path(str(Path(__file__).with_name("account.py")))["Account"]
created = runpy.run_path(str(Path(__file__).with_name("created.py")))
accepted_id = cast("Callable[[str, str], str]", created["accepted_id"])
keep_created = cast(
    "Callable[[PluginStore, tuple[str, str, str], str], Awaitable[None]]", created["keep_created"]
)
has_proof = cast(
    "Callable[[PluginStore, tuple[str, str, str], str], Awaitable[bool]]", created["has_proof"]
)
created_for = cast(
    "Callable[[PluginStore, tuple[str, str, str]], Awaitable[set[str]]]", created["created_for"]
)
prepare = cast(
    "Callable[[Callable[[str], None]], SshPreparation]",
    runpy.run_path(str(Path(__file__).with_name("prepare.py")))["preparation"],
)

POLL = 10
SETTLE = timedelta(minutes=2)
UNLISTED = "Ona did not list the environment"
GOALS = {"start": "RUNNING", "stop": "STOPPED", "delete": "DELETED"}
REQUESTED: dict[Action, Phase] = {"start": "starting", "stop": "stopping", "delete": "deleting"}
FORM = PlaceForm(
    kind="Ona",
    summary="A cloud machine",
    icon="cloud",
    fields=[
        FormField(key="name", label="Name", required=True, placeholder="Release machine"),
        FormField(
            key="source",
            label="Source",
            placeholder="https://github.com/owner/repository",
            help="A repository's HTTPS address or an Ona project ID; empty starts from scratch.",
        ),
        FormField(
            key="classId",
            label="Class",
            placeholder="Class ID",
            help="Empty uses the default class of the source or the organization.",
        ),
    ],
)
DELETE = Deletion(
    action="Delete machine",
    effect="Ona deletes the machine and everything on its disk.",
)


@dataclass(frozen=True)
class Pending:
    action: Action
    since: datetime

    def recent(self) -> bool:
        return datetime.now(UTC) - self.since < SETTLE

    def keeps(self, env: Environment) -> bool:
        goal = GOALS[self.action]
        return goal not in (env.desired, env.observed) and self.recent()


class Machine(SshPlace):
    def __init__(self, provider: Provider, id: str, name: str, initial: MachineState) -> None:
        self.provider, self.environment_id, self.machine = provider, id, initial
        endpoint = SshEndpoint(
            f"ona-{id}",
            name,
            f"{provider.key}:{id}",
            ssh_command(provider.cli.base, provider.cli.data, id),
            environment=provider.cli.environment,
            private_errors=True,
            connect_timeout=20.0,
        )
        self.pending: Pending | None = None
        self.preparation_failure: str | None = None
        self.observed = "CREATING"
        super().__init__(endpoint, provider.worker, provider.plugin.place_changed)

    async def update(self, phase: Phase, since: datetime) -> None:
        if phase != self.machine.phase:
            self.machine = self.machine.model_copy(update={"phase": phase, "since": since})
            self.provider.plugin.phase_changed(self)
            if phase != "running":
                reason = UNLISTED if phase == "unknown" else f"the machine is {phase}"
                self._report(PlaceState(reachable=False, reason=reason))
                await self.disconnect()

    def check_connection(self) -> None:
        if self.provider.machines.get(self.environment_id) is not self:
            raise PlaceUnreachableError("the Ona environment is no longer a place")
        if self.machine.phase == "unknown":
            raise PlaceUnreachableError(UNLISTED)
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

    @property
    def about(self) -> PlaceAbout:
        environment = self.provider.environments.get(self.environment_id)
        created = environment.metadata.created if environment is not None else None
        detail = "Ona environment" + (f" · created {created.day} {created:%b}" if created else "")
        made = self.environment_id in self.provider.made and not self.machine.protected
        return PlaceAbout(kind="Ona", icon="cloud", detail=detail, delete=DELETE if made else None)


class Limits(Protocol):
    def check(self, machines: Sequence[tuple[Phase, str]], *, creating: bool) -> None: ...

    def remember(self, error: LifecycleError) -> None: ...


@dataclass(frozen=True)
class Connection:
    cli: Ona
    worker: bytes
    key: str
    own: str | None
    own_unknown: bool


class Provider:
    id = "ona-place"

    def __init__(
        self, plugin: Plugin, connection: Connection, limits: Limits, manual: Setting[str]
    ) -> None:
        self.plugin = plugin
        self.cli, self.worker, self.key = connection.cli, connection.worker, connection.key
        self.own, self.own_unknown = connection.own, connection.own_unknown
        self.limits = limits
        self.manual = manual
        self.lock = asyncio.Lock()
        self.machines: dict[str, Machine] = {}
        self.environments: dict[str, Environment] = {}
        self.created_here: set[str] = set()
        self.made: set[str] = set()
        """The machines Qoqpit made, which it may delete."""
        self.account: Identity | None = None
        self.account_verified = False
        self.failure: str | None = None
        self.monitor: asyncio.Task[None] | None = None
        self.deletion_checks: set[asyncio.Task[None]] = set()
        self.keeper: Keeper | None = None
        self.closed = False

    @property
    def info(self) -> ProviderInfo:
        account = self.account
        return ProviderInfo(
            id=self.id,
            name="Ona",
            account=None if account is None else f"{account.name} ({account.org}, {account.id})",
            reason=self.failure,
            form=FORM,
        )

    def running(self) -> dict[str, str]:
        """The names of the places' machines that run now, by environment ID."""
        return {id: m.name for id, m in self.machines.items() if m.machine.phase == "running"}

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
        elif machine.name == env.id and env.metadata.name:
            machine.endpoint = replace(machine.endpoint, name=env.metadata.name)
        machine.observed = env.observed
        if machine.pending is None or not machine.pending.keeps(env):
            machine.pending = None
            await machine.update(phase, moment)

    async def check_account(self) -> Identity:
        self.account_verified = False
        try:
            account = await self.cli.identity()
        except LifecycleError as error:
            self.failure = str(error)
            raise
        if self.account is not None and self.account.key != account.key:
            self.failure = "the dedicated Ona account changed. Check it and restart Qoqpit."
            raise LifecycleError(self.failure)
        self.account = account
        self.account_verified = True
        return account

    async def check_after_failure(self) -> None:
        with suppress(LifecycleError):
            await self.check_account()

    async def allowed(self) -> set[str]:
        if self.own_unknown:
            return set()
        kept: set[str] = set()
        if self.account is not None:
            with suppress(OSError, ValueError, TypeError):
                kept = await created_for(self.plugin.store, self.account.key)
        self.made = (kept | self.created_here) - {self.own}
        return self.made | read_manual(self.plugin.value(self.manual)) - {self.own}

    def capacity(self) -> list[tuple[Phase, str]]:
        states = {id: (env.phase(), env.observed) for id, env in self.environments.items()}
        states.update(
            (id, (m.machine.phase, m.observed))
            for id, m in self.machines.items()
            if id in states or m.machine.phase in ("starting", "deleting")
        )
        return list(states.values())

    async def refresh(self) -> None:
        if self.closed:
            raise LifecycleError("the Ona place provider is closed")
        if not self.account_verified:
            await self.check_account()
        try:
            self.environments = {entry.id: entry for entry in await self.cli.environments()}
            await self.reconcile(await self.allowed())
        except LifecycleError as error:
            self.failure = str(error)
            await self.check_after_failure()
            raise
        self.failure = None

    async def reconcile(self, allowed: set[str]) -> None:
        for id in self.machines.keys() - allowed:
            removed = self.machines.pop(id)
            self.plugin.uncontribute(PLACES, removed)
            await removed.close()
        for id in sorted(allowed & self.environments.keys()):
            await self.update(self.environments[id])
        moment = datetime.now(UTC)
        for id in sorted(allowed - self.environments.keys()):
            machine = self.machines.get(id)
            if machine is None:
                self.add(id, id, "unknown", moment)
            elif machine.machine.phase != "gone" and not (
                machine.pending and machine.pending.recent()
            ):
                await machine.update("unknown", moment)

    async def confirm_target(self, machine: Machine) -> None:
        if machine.environment_id in self.environments or machine.machine.phase == "gone":
            return
        detail = await self.lookup(machine.environment_id)
        if detail is None:
            raise LifecycleError("Ona could not confirm the environment")
        await self.update(detail)

    async def lookup(self, id: str) -> Environment | None:
        try:
            detail = await self.cli.environment_by_id(id)
        except LifecycleError:
            await self.check_after_failure()
            raise
        if detail is None:
            await self.check_account()
        return detail

    async def confirm_deletion(self, machine: Machine, pending: Pending) -> None:
        id = machine.environment_id
        while pending.recent():
            await asyncio.sleep(POLL)
            async with self.lock:
                if self.machines.get(id) is not machine or machine.machine.phase == "gone":
                    return
                if self.failure is not None or id in self.environments:
                    continue
                with suppress(LifecycleError):
                    detail = await self.lookup(id)
                    if detail is None or detail.observed == "DELETED":
                        machine.pending = None
                        await machine.update("gone", datetime.now(UTC))
                        return

    async def create(self, description: MachineDescription) -> Machine:
        options = create_arguments(description.options)
        async with self.lock:
            if self.own_unknown:
                raise LifecycleError("Identify the kernel's Ona environment before creating.")
            account = await self.check_account()
            await self.refresh()
            self.limits.check(self.capacity(), creating=True)
            name_option = f"--name={description.name}"
            args = ("environment", "create", *options, name_option, "--dont-wait")
            with anyio.CancelScope(shield=True):
                try:
                    output = await self.cli.run(args, "create the environment", logs=True)
                except LifecycleError as error:
                    error.details.setdefault("cliExitStatus", None)
                    self.limits.remember(error)
                    await self.check_after_failure()
                    raise
                id = accepted_id(output, ID)
                if id == self.own:
                    raise LifecycleError("Ona returned the kernel's own ID.", cliExitStatus=0)
                await keep_created(self.plugin.store, account.key, id)
                self.created_here.add(id)
                self.made.add(id)
                moment = datetime.now(UTC)
                machine = self.add(id, description.name, "starting", moment)
                machine.pending = Pending("start", moment)
            return machine

    async def change(self, machine: Machine, action: Action) -> None:
        async with self.lock:
            await self.check_account()
            await self.refresh()
            if self.machines.get(machine.environment_id) is not machine:
                raise LifecycleError("the Ona environment is no longer a place")
            if action != "start" and machine.machine.protected:
                raise LifecycleError("this machine may be running the kernel")
            await self.confirm_target(machine)
            phase = machine.machine.phase
            if phase == REQUESTED[action] or (phase, action) in (
                ("running", "start"),
                ("stopped", "stop"),
                ("gone", "delete"),
            ):
                return
            if phase in ("deleting", "gone"):
                raise LifecycleError(f"the machine is {phase}")
            if action == "start":
                self.limits.check(self.capacity(), creating=False)
            with anyio.CancelScope(shield=True):
                try:
                    await self.cli.run(
                        ("environment", action, machine.environment_id, "--dont-wait"),
                        f"{action} the environment",
                    )
                except LifecycleError as error:
                    await self.check_after_failure()
                    if isinstance(error, OnaCommandError) and error.quota is not None:
                        self.limits.remember(error.quota)
                        raise error.quota from None
                    raise
                moment = datetime.now(UTC)
                machine.pending = Pending(action, moment)
                await machine.update(REQUESTED[action], moment)
                machine.allow_preparation()
                if action == "delete" and not self.closed:
                    check = asyncio.create_task(self.confirm_deletion(machine, machine.pending))
                    self.deletion_checks.add(check)
                    check.add_done_callback(self.deletion_checks.discard)

    async def watch(self) -> None:
        while True:
            await asyncio.sleep(POLL)
            async with self.lock:
                with suppress(LifecycleError):
                    await self.refresh()

    async def close(self) -> None:
        self.closed = True
        checks = list(self.deletion_checks)
        if self.monitor is not None:
            checks.append(self.monitor)
        for task in checks:
            task.cancel()
        await asyncio.gather(*checks, return_exceptions=True)
        async with self.lock, asyncio.TaskGroup() as tasks:
            for machine in self.machines.values():
                tasks.create_task(machine.close())


async def setup(plugin: Plugin) -> None:
    manual = plugin.setting(manual_setting)
    account = Account(plugin)
    found = await account.configured(configure)
    keep, let_go = plugin.setting(KEEP), plugin.setting(LET_GO)
    if found is None or plugin.data is None:
        plugin.setting(kernel_setting("unset" if on_ona() else "elsewhere"))
        return
    base, environment, own, unknown = found
    where = "kept" if own else "unknown" if unknown else "elsewhere"
    keep_kernel = plugin.setting(kernel_setting(where))
    cli = Ona(base, plugin.data, environment)
    worker = await ssh_worker()
    key = await plugin.store.machine_id()
    connection = Connection(cli, worker, key, own, unknown)
    provider = Provider(plugin, connection, limits_for(0, 0), manual)
    account.provider = provider
    plugin.contribute(LIFECYCLE_PROVIDERS, provider)
    plugin.on_close(provider.close)
    keeper = provider.keeper = Keeper(plugin, provider, (keep, let_go, keep_kernel))
    plugin.contribute(PROBLEMS, keeper)
    plugin.run(keeper.job)
    with suppress(LifecycleError):
        await provider.refresh()
    provider.monitor = asyncio.create_task(provider.watch())

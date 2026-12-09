"""Keep the Ona machines Qoqpit uses awake by Ona's own keep-alive, and let each go a set
time after its last use, so an unused machine still stops.

A place's machine is used while one of its sessions starts, works or waits for the person,
or runs idle with a message waiting for its agent; the kernel's own machine while any
session anywhere is used so. Each machine kept awake has one `ona environment keep-alive`
in a process group of its own, which ends when the machine is let go, stops or is no longer
a place. A keep-alive that fails, such as for an ended sign-in or a refusal, is a warning
by Settings naming the machine, and is tried again after a while."""

import logging
import os
import re
import runpy
import signal
import subprocess
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

import anyio
from anyio.abc import Process, TaskGroup

from qoqpit.plugin_api import Plugin, Problem, Setting

log = logging.getLogger(__name__)
keep_alive = cast(
    "Callable[[tuple[str, ...], str, int], tuple[str, ...]]",
    runpy.run_path(str(Path(__file__).with_name("commands.py")))["keep_alive"],
)

TICK = 10.0
"""Seconds between two looks at the sessions."""
RETRY = 300.0
"""Seconds before a keep-alive that failed is tried again."""
CONFIRM = 60.0
"""Seconds a keep-alive runs before an earlier failure of it is forgotten."""
END_WAIT = 5.0
BUSY = frozenset({"starting", "working", "waiting"})
RUNS = frozenset({"idle", "working", "waiting"})
WAITING = frozenset({"queued", "offered"})
SECTION = "Keep awake"
KERNEL_NAME = "The kernel's machine"
SIGN_IN = re.compile(
    r"unauthenticated|unauthori[sz]ed|\b401\b|expired|log ?in|sign ?in", re.IGNORECASE
)
MINUTES = (5, 10, 15, 30, 60)
NOT_KEPT = "The machine could not be kept awake and may stop."

KEEP = Setting(
    name="keepAwake",
    value_type=bool,
    default=True,
    label="Keep machines with sessions awake",
    description="While a session works, waits for you or has a queued message.",
    section=SECTION,
)
LET_GO = Setting(
    name="letGoAfter",
    value_type=int,
    default=15,
    label="Let an unused machine go after",
    description="Counted from when its last session stopped working or waiting.",
    choices=MINUTES,
    choice_labels=(*(f"{minutes} minutes" for minutes in MINUTES[:-1]), "1 hour"),
    section=SECTION,
)
KERNEL_TEXTS = {
    "kept": "Qoqpit itself runs on an Ona machine. It stays on while any session works, so"
    " this page keeps answering.",
    "unknown": "Qoqpit itself runs on an Ona machine whose ID it cannot tell, so it cannot keep"
    " it awake. Set the kernel's Ona environment ID under Account.",
    "unset": "Qoqpit itself runs on an Ona machine. Once the Ona account below is set, it stays"
    " on while any session works.",
    "elsewhere": "Qoqpit does not run on an Ona machine now; when it does, the machine stays on"
    " while any session works.",
}


def kernel_setting(where: str) -> Setting[bool]:
    """The switch for the kernel's machine, its description saying whether Qoqpit runs on
    an Ona machine and keeps it awake: `where` is a key of `KERNEL_TEXTS`."""
    return Setting(
        name="keepKernelAwake",
        value_type=bool,
        default=True,
        label="Keep the kernel's machine awake",
        description=KERNEL_TEXTS[where],
        section=SECTION,
    )


def on_ona() -> bool:
    """Whether the kernel's process runs in an Ona environment."""
    names = ("ONA_ENVIRONMENT_ID", "GITPOD_ENVIRONMENT_ID", "ONA_API_URL", "GITPOD_API_URL")
    return any(os.environ.get(name) for name in names)


@dataclass(frozen=True)
class Failure:
    title: str
    text: str
    since: float


def failure(errors: str | None, moment: float) -> Failure:
    """What a keep-alive's error output says, in the words of the warning, None when the CLI
    could not be opened; Ona's own words may name private details, so they are not shown."""
    if errors is None:
        return Failure("the Ona CLI could not be opened", NOT_KEPT, moment)
    if SIGN_IN.search(errors):
        return Failure(
            "the Ona sign-in expired",
            f"{NOT_KEPT} Sign in to the plugin's Ona account again to keep it on.",
            moment,
        )
    return Failure("Ona refused to keep it awake", NOT_KEPT, moment)


@dataclass
class Hold:
    """One machine's keep-alive while it runs."""

    scope: anyio.CancelScope
    started: float
    process: Process | None = None


Reader = Callable[..., Awaitable[Any]]


class Cli(Protocol):
    @property
    def base(self) -> tuple[str, ...]: ...

    @property
    def environment(self) -> Mapping[str, str]: ...


class Places(Protocol):
    """The provider: its Ona CLI, the places' machines that run now, by environment ID, with
    their names, and the kernel's machine, or `own_unknown` when it runs on Ona but its ID
    is not known."""

    @property
    def cli(self) -> Cli: ...

    @property
    def own(self) -> str | None: ...

    @property
    def own_unknown(self) -> bool: ...

    def running(self) -> Mapping[str, str]: ...


@dataclass
class Keeper:
    """Holds a keep-alive for each machine in use; `read` is how it asks the kernel, which
    a test may replace."""

    plugin: Plugin
    places: Places
    settings: tuple[Setting[bool], Setting[int], Setting[bool]]
    clock: Callable[[], float] = time.monotonic
    used: dict[str, float] = field(default_factory=dict)
    """When each machine was last in use, by the clock."""
    holds: dict[str, Hold] = field(default_factory=dict)
    failures: dict[str, Failure] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    group: TaskGroup | None = None
    started: anyio.Event = field(default_factory=anyio.Event)
    lock: anyio.Lock = field(default_factory=anyio.Lock)

    def __post_init__(self) -> None:
        self.read: Reader = self.plugin.call
        self.own = self.places.own or ""

    @property
    def id(self) -> str:
        """Its id among the sources of warnings."""
        return self.plugin.id

    async def job(self) -> None:
        async with anyio.create_task_group() as group:
            self.group = group
            self.started.set()
            try:
                while True:
                    try:
                        await self.tick()
                    except Exception:
                        log.exception("the Ona machines in use could not be kept awake")
                    await anyio.sleep(TICK)
            finally:
                self.group = None
                group.cancel_scope.cancel()

    async def in_use(self) -> tuple[set[str], bool]:
        """The places with a session in use, and whether any session is."""
        places: set[str] = set()
        for session in (await self.read("kernel.sessions.list"))["sessions"]:
            state = session["state"]
            if state in BUSY or (state in RUNS and await self.waiting(session["id"])):
                places.add(session["place"])
        return places, bool(places)

    async def waiting(self, id: str) -> bool:
        """Whether a message waits for the session's agent."""
        listed = await self.read("kernel.messages.list", {"session": id, "limit": 500})
        return any(
            message["recipient"] == id and message["state"] in WAITING
            for message in listed["messages"]
        )

    def kept(self, id: str, now: float, *, used: bool, let_go: float) -> bool:
        if used:
            self.used[id] = now
        return id in self.used and now - self.used[id] < let_go

    async def tick(self) -> None:
        keep, let_go_after, keep_kernel = self.settings
        async with self.lock:
            places, any_used = await self.in_use()
            now, let_go = self.clock(), self.plugin.value(let_go_after) * 60
            running = self.places.running() if self.plugin.value(keep) else {}
            wanted = {
                id: name
                for id, name in running.items()
                if self.kept(id, now, used=f"ona-{id}" in places, let_go=let_go)
            }
            kernel = self.plugin.value(keep_kernel) and (self.own or self.places.own_unknown)
            if kernel and self.kept(self.own, now, used=any_used, let_go=let_go):
                wanted[self.own] = KERNEL_NAME
            for id in self.holds.keys() - wanted.keys():
                self.holds.pop(id).scope.cancel()
            for id in self.failures.keys() - wanted.keys():
                del self.failures[id]
            self.names = wanted
            for id in wanted:
                self.hold(id, now, int(let_go))

    def hold(self, id: str, now: float, seconds: int) -> None:
        held, failed = self.holds.get(id), self.failures.get(id)
        if held is not None:
            if failed is not None and now - held.started >= CONFIRM:
                del self.failures[id]
            return
        if not id:
            self.failures[id] = Failure(
                "its Ona environment ID is unknown",
                "Qoqpit cannot keep it awake. Set the kernel's Ona environment ID under Account.",
                now,
            )
            return
        if self.group is None or (failed is not None and now - failed.since < RETRY):
            return
        held = self.holds[id] = Hold(anyio.CancelScope(), now)
        self.group.start_soon(self.keep_alive, id, held, seconds)

    async def keep_alive(self, id: str, held: Hold, seconds: int) -> None:
        errors: bytes | None = b""
        status: int | None = None
        cli = self.places.cli
        with held.scope:
            try:
                process = held.process = await anyio.open_process(
                    keep_alive(cli.base, id, seconds),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    env=cli.environment,
                    start_new_session=True,
                )
            except OSError:
                errors = None
            else:
                kept = b""
                try:
                    if process.stderr is not None:
                        async for chunk in process.stderr:
                            kept = errors = (kept + chunk)[-4096:]
                    status = await process.wait()
                finally:
                    with anyio.CancelScope(shield=True):
                        await end(process)
        if self.holds.get(id) is held:
            del self.holds[id]
            if status == 0:
                self.failures.pop(id, None)
            elif not held.scope.cancel_called:
                said = None if errors is None else errors.decode(errors="replace")
                self.failures[id] = failure(said, self.clock())

    async def problems(self) -> list[Problem]:
        """The keep-alives that failed: the places' machines by name, then the kernel's."""
        found = sorted(self.failures, key=lambda id: (id == self.own, self.names.get(id, id)))
        return [
            Problem(
                source="place" if id != self.own else "plugin",
                id=f"ona-{id}" if id != self.own else self.plugin.id,
                title=f"{self.names.get(id, id)}: {self.failures[id].title}",
                reason=self.failures[id].text,
                page=self.plugin.id,
            )
            for id in found
        ]


async def end(process: Process) -> None:
    """End a keep-alive's process group while its leader is not yet collected, so no other
    process can hold its number."""
    if process.returncode is None:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        with anyio.move_on_after(END_WAIT):
            await process.wait()
            return
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    await process.wait()

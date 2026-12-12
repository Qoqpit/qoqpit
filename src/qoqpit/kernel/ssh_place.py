"""One worker per place, with independently cancellable requests over its pipes."""

import asyncio
import base64
import re
from abc import ABC, abstractmethod
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Callable,
    Collection,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio

from qoqpit.kernel import ssh_bootstrap
from qoqpit.kernel.data import KeptFiles
from qoqpit.kernel.file_lines import FileLine, LineBuffer, line_bytes
from qoqpit.kernel.places import (
    Attachment,
    CommandResult,
    PlaceError,
    PlaceState,
    PlaceUnreachableError,
    TerminalInfo,
    TerminalSpec,
    launch_files,
)
from qoqpit.kernel.ssh_bootstrap import SshPreparation, start_worker
from qoqpit.kernel.ssh_transport import Control, Transport
from qoqpit.kernel.tmux import TmuxAttachment
from qoqpit.kernel.tmux_shared import SharedTmux
from qoqpit.remote.ssh_place import FollowCursor

CONNECT = ssh_bootstrap.CONNECT
SshEndpoint = ssh_bootstrap.SshEndpoint
RETRY = 0.5
MAX_RETRY = 60.0
HEALTHY_FOR = 60.0
IDLE = 60.0
PING_INTERVAL = 12.0
PING_TIMEOUT = 5.0
SESSION_FOLDER = (Path(__file__).parents[1] / "remote" / "session_folder.py").read_text(
    encoding="utf-8"
)
SSH_OPTIONS = (
    "-T",
    "-oBatchMode=yes",
    "-oStrictHostKeyChecking=yes",
    "-oUpdateHostKeys=no",
    "-oClearAllForwardings=yes",
    "-oForwardAgent=no",
    "-oForwardX11=no",
    "-oEnableEscapeCommandline=no",
    "-oEscapeChar=none",
    "-oPermitLocalCommand=no",
    "-oControlPath=none",
    "-oControlMaster=no",
    "-oControlPersist=no",
    "-oForkAfterAuthentication=no",
    "-oRemoteCommand=none",
    "-oSessionType=default",
    "-oStdinNull=no",
    "-oConnectTimeout=3",
    "-oConnectionAttempts=1",
    "-oServerAliveInterval=5",
    "-oServerAliveCountMax=3",
    "-oLogLevel=ERROR",
)


class WorkerPlace(ABC):
    connection = "the SSH connection"
    computer = "the SSH computer"
    description = "the SSH place"

    @property
    @abstractmethod
    def id(self) -> str: ...

    @property
    @abstractmethod
    def name(self) -> str: ...

    def __init__(self, report: Callable[[str, PlaceState], None]) -> None:
        self.transport: Transport | None = None
        self.lock = asyncio.Lock()
        self.failed_until = 0.0
        self.delay = RETRY
        self.health = PlaceState(reachable=False, reason=f"{self.connection} has not opened")
        self.report = report
        self.monitor: asyncio.Task[None] | None = None
        self._shutdown: asyncio.Task[None] | None = None
        self.closed = False
        self._opened_at = self._last_use = 0.0
        self._users = 0
        self._activity = asyncio.Event()
        self._idle_closing = False
        self._known: dict[str, TerminalInfo] = {}
        self.terminal_clients = SharedTmux(self, self._open_control)

    def check_connection(self) -> None:
        """A provider can require that its machine is running before opening the worker."""
        return

    def _check_open(self) -> None:
        self.check_connection()
        if self.closed:
            raise PlaceUnreachableError(f"{self.description} is closed")

    @abstractmethod
    async def _open(self) -> Transport:
        """Open a ready worker over the place's connection."""

    async def connect(self) -> Transport:
        async with self.lock:
            self._check_open()
            if (current := self.transport) is not None:
                if not current.reader.done() and current.failure is None:
                    return current
                await self._dropped(current)
            clock = asyncio.get_running_loop().time
            if clock() < self.failed_until:
                raise PlaceUnreachableError(self.health.reason)
            try:
                self.transport = transport = await self._open()
                self._check_open()
            except PlaceUnreachableError as error:
                self._retry_after(str(error))
                await self._discard_transport()
                raise
            self._opened_at = self._last_use = clock()
            self.monitor = asyncio.create_task(self._monitor(transport))
            self._report(PlaceState(reachable=True))
            return transport

    def _report(self, state: PlaceState) -> None:
        if state != self.health:
            self.health = state
            self.report(self.id, state)

    def _retry_after(self, reason: str) -> None:
        self.failed_until = asyncio.get_running_loop().time() + self.delay
        self.delay = min(self.delay * 2, MAX_RETRY)
        self._report(PlaceState(reachable=False, reason=reason))

    def _reset_healthy_delay(self) -> None:
        if asyncio.get_running_loop().time() - self._opened_at >= HEALTHY_FOR:
            self.delay = RETRY

    async def _dropped(self, transport: Transport) -> None:
        self._reset_healthy_delay()
        self._retry_after(transport.failure or f"{self.connection} closed")
        await self._discard_transport()

    @contextmanager
    def _using(self) -> Iterator[None]:
        self._users += 1
        if self._users == 1:
            self._activity.set()
        try:
            yield
        finally:
            self._users -= 1
            if not self._users:
                self._last_use = asyncio.get_running_loop().time()
                self._activity.set()

    def _idle_in(self) -> float:
        return max(0.0, self._last_use + IDLE - asyncio.get_running_loop().time())

    async def _monitor(self, transport: Transport) -> None:
        async with asyncio.TaskGroup() as tasks:
            watchdog = tasks.create_task(transport.watchdog(PING_INTERVAL, PING_TIMEOUT))
            try:
                await self._watch_transport(transport)
            finally:
                watchdog.cancel()

    async def _watch_transport(self, transport: Transport) -> None:
        while self.transport is transport:
            self._activity.clear()
            await transport.wait_for_change(
                self._activity, None if self._users else self._idle_in()
            )
            async with self.lock:
                if self.closed or self.transport is not transport:
                    return
                if transport.failure is not None:
                    await self._dropped(transport)
                elif not self._users and self._idle_in() == 0:
                    self._idle_closing = True
                    try:
                        self._reset_healthy_delay()
                        await self._discard_transport()
                    finally:
                        self._idle_closing = False

    async def _discard_transport(self) -> None:
        if self.transport is not None:
            await self.transport.close()
            self.transport = None

    async def disconnect(self) -> None:
        async with self.lock:
            await self._discard_transport()
            self._known.clear()

    async def close(self) -> None:
        if self._shutdown is None:
            self.closed = True
            self._report(PlaceState(reachable=False, reason=f"{self.description} is closed"))
            self._shutdown = asyncio.create_task(self._finish_close())
        await asyncio.shield(self._shutdown)

    async def _finish_close(self) -> None:
        try:
            await self.terminal_clients.close()
        finally:
            await self.disconnect()
        if self.monitor is not None:
            await self.monitor

    def _known_listing(self) -> tuple[PlaceState, list[TerminalInfo]]:
        cooling_down = asyncio.get_running_loop().time() < self.failed_until
        if self.closed or cooling_down:
            return self.health, []
        if self.lock.locked() and not self._idle_closing:
            return self._reconnecting(), []
        return PlaceState(reachable=True), [self._known[name] for name in sorted(self._known)]

    def _reconnecting(self) -> PlaceState:
        reason = f"reconnecting to {self.computer} ({self.health.reason})"
        return PlaceState(reachable=False, reason=reason)

    async def _list_known(self) -> tuple[PlaceState, list[TerminalInfo]]:
        try:
            self.check_connection()
        except PlaceUnreachableError as error:
            return PlaceState(reachable=False, reason=str(error)), []
        transport = self.transport
        if transport is not None and not self._idle_closing and not self.closed:
            try:
                return PlaceState(reachable=True), await self._terminals(transport)
            except PlaceUnreachableError:
                if self.transport is transport and not self._idle_closing:
                    raise
        return self._known_listing()

    async def state(self) -> PlaceState:
        if (
            not self._idle_closing
            and self.transport is not None
            and (failure := self.transport.failure) is not None
        ):
            return PlaceState(reachable=False, reason=failure)
        try:
            with self._using():
                await self.connect()
        except PlaceUnreachableError as error:
            return PlaceState(reachable=False, reason=str(error))
        return PlaceState(reachable=True)

    async def ask(self, operation: str, *args: object) -> Any:
        with self._using():
            return await (await self.connect()).ask(operation, *args)

    async def start(self, spec: TerminalSpec) -> TerminalInfo:
        with self._using():
            transport = await self.connect()
            if spec.secrets and (await transport.ready) is not True:
                raise PlaceError(f"{self.computer} cannot verify a private launch socket's peer")
            pid = await transport.ask(
                "start",
                {
                    "name": spec.name,
                    "command": list(spec.command),
                    "folder": spec.folder,
                    "environment": dict(spec.environment),
                    "secrets": dict(spec.secrets),
                    "width": spec.width,
                    "height": spec.height,
                    "owner": spec.launch_owner,
                    "witness": spec.launch_witness,
                },
            )
        terminal = TerminalInfo(
            spec.name, alive=True, width=spec.width, height=spec.height, pid=pid
        )
        self._known[spec.name] = terminal
        return terminal

    async def terminals(self) -> list[TerminalInfo]:
        with self._using():
            return await self._terminals(await self.connect())

    async def _terminals(self, transport: Transport) -> list[TerminalInfo]:
        listing = await transport.ask("terminals")
        found = [
            TerminalInfo(name, dead != "1", int(width), int(height), int(pid) if pid else None)
            for name, dead, width, height, pid in sorted(listing)
        ]
        if self.transport is transport:
            self._known = {terminal.name: terminal for terminal in found}
        return found

    @asynccontextmanager
    async def _open_control(self, name: str) -> AsyncIterator[TmuxAttachment]:
        transport = await self.connect()
        control = Control(transport, uuid4().hex)
        client = TmuxAttachment(control.readline, control.write, f"={name}:")
        try:
            await transport.ask("attach", control.handle, name)
            await client.begin()
            yield client
        finally:
            await control.close()

    @asynccontextmanager
    async def _attach(self, name: str) -> AsyncIterator[Attachment]:
        launch_files(name, {}, ())
        with self._using():
            async with self.terminal_clients.attach(name) as view:
                yield view

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        return self._attach(name)

    async def end(self, name: str) -> None:
        launch_files(name, {}, ())
        await self.ask("end", name)
        self._known.pop(name, None)

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        code, stdout, stderr, timed_out = await self.ask("run", list(command), folder, time_limit)
        return CommandResult(code, base64.b64decode(stdout), base64.b64decode(stderr), timed_out)

    async def ensure_session_folder(self, folder: str) -> None:
        """Use the worker's default directory, also for the local place."""
        command = ["python3", "-I", "-c", SESSION_FOLDER, folder]
        result = await WorkerPlace.run(self, command, 10)
        if result.timed_out:
            raise PlaceError(f"preparing the folder on {self.name} timed out")
        if result.exit_code != 0:
            reason = result.stderr.decode(errors="replace").strip() or "folder preparation failed"
            raise PlaceError(f"could not prepare the folder on {self.name}: {reason}")

    async def prepare(
        self, launch: str, files: Mapping[str, bytes], executable: Collection[str] = ()
    ) -> str:
        checked = launch_files(launch, files, executable)
        encoded = {
            str(path): (base64.b64encode(data).decode(), mode)
            for path, (data, mode) in checked.items()
        }
        return str(await self.ask("prepare", launch, encoded))

    async def discard(self, launch: str) -> None:
        launch_files(launch, {}, ())
        await self.ask("discard", launch)

    async def worktree_root(self) -> str:
        return str(await self.ask("worktree_root"))

    async def read_file(self, path: str) -> bytes:
        return base64.b64decode(await self.ask("read", path))

    def follow(self, path: str, *, from_start: bool = False) -> AsyncIterator[bytes]:
        return line_bytes(self.follow_lines(path, from_start=from_start))

    async def _follow_origin(self, _path: str) -> tuple[FollowCursor, bool]:
        return (None, 0, ""), True

    async def follow_lines(
        self, path: str, *, from_start: bool = False
    ) -> AsyncGenerator[FileLine]:
        cursor, tail = ((None, 0, ""), False) if from_start else await self._follow_origin(path)
        buffer = LineBuffer()
        with self._using():
            while not self.closed:
                try:
                    result = await self.ask("follow", path, cursor, tail)
                except PlaceUnreachableError:
                    await asyncio.sleep(RETRY)
                    continue
                tail = False
                if result is None:
                    continue
                identity, offset, anchor, reset, encoded = result
                cursor = identity, offset, anchor
                if reset:
                    buffer = LineBuffer()
                if encoded:
                    data = base64.b64decode(encoded)
                    for line in buffer.feed(offset - len(data), data):
                        yield line


class SshPlace(WorkerPlace):
    credential_scope = "remote"
    receives_login = True

    def __init__(
        self, endpoint: SshEndpoint, worker: bytes, report: Callable[[str, PlaceState], None]
    ) -> None:
        super().__init__(report)
        self.endpoint = endpoint
        self.root = sha256(endpoint.key.encode()).hexdigest()[:32]
        self.worker = worker
        self._preparing: PlaceState | None = None

    @property
    def id(self) -> str:
        return self.endpoint.id

    @property
    def name(self) -> str:
        return self.endpoint.name

    async def list_known(self) -> tuple[PlaceState, list[TerminalInfo]]:
        return await self._list_known()

    async def state(self) -> PlaceState:
        if self.lock.locked() and self.transport is None:
            return self._reconnecting()
        return await super().state()

    async def prepare_connection(self) -> SshPreparation | None:
        """An eligible provider can prepare the machine before the worker starts."""
        return None

    def _begin_preparing(self, reason: str) -> None:
        self._preparing = PlaceState(reachable=False, reason=reason)
        self._report(self._preparing)

    async def _open(self) -> Transport:
        preparation = await self.prepare_connection()
        self._check_open()
        previous = self.health
        try:
            return await start_worker(
                self.endpoint, self.root, self.worker, preparation, self._begin_preparing
            )
        except PlaceUnreachableError as error:
            if preparation is not None:
                preparation.refused(str(error))
            raise
        except BaseException:
            if self._preparing is not None:
                self._report(previous)
            raise
        finally:
            self._preparing = None

    def _reconnecting(self) -> PlaceState:
        if self._preparing is not None:
            return self._preparing
        return super()._reconnecting()


def _machine_id(text: str) -> str | None:
    # The full text is part of the existing endpoint's root.
    return text if re.fullmatch(r"[0-9a-fA-F]{32}", text.strip()) else None


def ssh_identity(folder: Path | None, files: KeptFiles | None = None) -> str:
    if folder is None:
        return uuid4().hex
    value = (files or KeptFiles()).identity(folder / "machine-id", _machine_id, lambda: uuid4().hex)
    if value is None:
        raise OSError("the machine id could not be kept")
    return value


def worker_path() -> Path:
    return Path(__file__).parents[1] / "remote" / "ssh_place.py"


async def ssh_worker() -> bytes:
    source = await anyio.to_thread.run_sync(worker_path().read_bytes)
    return source.hex().encode() + b"\n"

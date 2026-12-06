"""One SSH process per place, with independently cancellable requests over its pipes."""

import asyncio
import base64
import json
import re
import shlex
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
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio

from qoqpit.kernel.data import KeptFiles
from qoqpit.kernel.file_lines import FileLine, LineBuffer, line_bytes
from qoqpit.kernel.places import (
    Attachment,
    CommandResult,
    PlaceError,
    PlaceState,
    PlaceUnreachableError,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalSpec,
    launch_files,
)
from qoqpit.kernel.ssh_transport import Control, Transport
from qoqpit.kernel.tmux import TmuxAttachment

CONNECT = 4
RETRY = 0.5
MAX_RETRY = 60.0
HEALTHY_FOR = 60.0
IDLE = 60.0
PING_INTERVAL = 12.0
PING_TIMEOUT = 5.0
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
BOOT = (
    "import sys\n"
    "if sys.version_info < (3, 11):\n"
    "    sys.exit('Python 3.11 or later is required on the SSH computer')\n"
    "exec(compile(bytes.fromhex(sys.stdin.buffer.readline().decode()), 'ssh_place.py', 'exec'))\n"
)


class SshAttachment:
    def __init__(self, place: "SshPlace", name: str) -> None:
        self.place, self.name = place, name
        self.control: Control | None = None
        self.client: TmuxAttachment | None = None
        self.lock = asyncio.Lock()

    async def open(self) -> TmuxAttachment:
        async with self.lock:
            active = self.control is not None and self.control.transport.failure is None
            if active and self.client is not None:
                return self.client
            transport = await self.place.connect()
            control = Control(transport, uuid4().hex)
            client = TmuxAttachment(control.readline, control.write, f"={self.name}:")
            try:
                await transport.ask("attach", control.handle, self.name)
                await client.begin()
            except BaseException:
                await control.close()
                raise
            self.control, self.client = control, client
            return client

    async def read(self) -> bytes:
        while not self.place.closed:
            try:
                return await (await self.open()).read()
            except PlaceUnreachableError:
                await asyncio.sleep(RETRY)
            except TerminalNotFoundError:
                return b""
        return b""

    async def read_joined(self) -> bytes:
        return await (await self.open()).read_joined()

    async def send(self, data: bytes) -> None:
        await (await self.open()).send(data)

    async def resize(self, width: int, height: int) -> None:
        await (await self.open()).resize(width, height)

    async def close(self) -> None:
        if self.control is not None:
            await self.control.close()


@dataclass(frozen=True)
class SshEndpoint:
    id: str
    name: str
    key: str
    command: Sequence[str]
    folder: str | None = None
    environment: Mapping[str, str] | None = None
    private_errors: bool = False
    connect_timeout: float = CONNECT


class SshPlace:
    credential_scope = "remote"
    receives_login = True

    def __init__(
        self, endpoint: SshEndpoint, worker: bytes, report: Callable[[str, PlaceState], None]
    ) -> None:
        self.endpoint = endpoint
        self.root = sha256(endpoint.key.encode()).hexdigest()[:32]
        self.worker = worker
        self.transport: Transport | None = None
        self.lock = asyncio.Lock()
        self.failed_until = 0.0
        self.delay = RETRY
        self.health = PlaceState(reachable=False, reason="the SSH connection has not opened")
        self.report = report
        self.monitor: asyncio.Task[None] | None = None
        self._shutdown: asyncio.Task[None] | None = None
        self.closed = False
        self._opened_at = self._last_use = 0.0
        self._users = 0
        self._activity = asyncio.Event()
        self._idle_closing = False
        self._known: dict[str, TerminalInfo] = {}

    @property
    def id(self) -> str:
        return self.endpoint.id

    @property
    def name(self) -> str:
        return self.endpoint.name

    def check_connection(self) -> None:
        """A provider can require that its machine is running before SSH is attempted."""

    def _check_open(self) -> None:
        self.check_connection()
        if self.closed:
            raise PlaceUnreachableError("the SSH place is closed")

    async def _open(self) -> Transport:
        python = shlex.join(
            ["python3", "-I", "-u", "-X", "utf8", "-c", BOOT, self.root, self.endpoint.folder or ""]
        )
        missing = "python3 is not installed on the SSH computer"
        refusal = (
            shlex.join(["printf", "%s\\n", json.dumps([0, "unreachable", missing])])
            if self.endpoint.private_errors
            else f"echo {shlex.quote(missing)} >&2"
        )
        command = f"command -v python3 >/dev/null || {{ {refusal}; exit 127; }}; exec {python}"
        try:
            transport = await Transport.open(
                (*self.endpoint.command, "sh", "-c", shlex.quote(command)),
                self.endpoint.environment,
                private_errors=self.endpoint.private_errors,
            )
        except FileNotFoundError as error:
            raise PlaceUnreachableError(
                "the SSH client is not available on the kernel computer"
            ) from error
        try:
            transport.stdin.write(self.worker)
            async with asyncio.timeout(self.endpoint.connect_timeout):
                await transport.ready
        except BaseException as error:
            with anyio.CancelScope(shield=True):
                await transport.close()
            if isinstance(error, TimeoutError):
                reason = "the SSH computer timed out during connection"
                raise PlaceUnreachableError(reason) from error
            raise
        return transport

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
        self._retry_after(transport.failure or "the SSH connection closed")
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
            self._report(PlaceState(reachable=False, reason="the SSH place is closed"))
            self._shutdown = asyncio.create_task(self._finish_close())
        await asyncio.shield(self._shutdown)

    async def _finish_close(self) -> None:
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
        reason = f"reconnecting to the SSH computer ({self.health.reason})"
        return PlaceState(reachable=False, reason=reason)

    async def list_known(self) -> tuple[PlaceState, list[TerminalInfo]]:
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
        if self.lock.locked() and self.transport is None:
            return self._reconnecting()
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
                raise PlaceError("the SSH computer cannot verify a private launch socket's peer")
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
            TerminalInfo(name, dead != "1", int(width), int(height), int(pid))
            for name, dead, width, height, pid in sorted(listing)
        ]
        if self.transport is transport:
            self._known = {terminal.name: terminal for terminal in found}
        return found

    @asynccontextmanager
    async def _attach(self, name: str) -> AsyncIterator[Attachment]:
        launch_files(name, {}, ())
        attachment = SshAttachment(self, name)
        with self._using():
            try:
                await attachment.open()
                yield attachment
            finally:
                await attachment.close()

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

    async def follow_lines(
        self, path: str, *, from_start: bool = False
    ) -> AsyncGenerator[FileLine]:
        cursor: tuple[list[int] | None, int, str] = (None, 0, "")
        buffer, tail = LineBuffer(), not from_start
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


async def ssh_worker() -> bytes:
    path = Path(__file__).parents[1] / "remote" / "ssh_place.py"
    source = await anyio.to_thread.run_sync(path.read_bytes)
    return source.hex().encode() + b"\n"

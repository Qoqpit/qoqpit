"""One SSH process per place, with independently cancellable requests over its pipes."""

import asyncio
import base64
import json
import shlex
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from itertools import count
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

import anyio
from pydantic import StringConstraints, TypeAdapter

from qoqpit.plugin_api import (
    PLACES,
    ApiModel,
    Attachment,
    CommandResult,
    PlaceError,
    PlaceState,
    PlaceUnreachableError,
    Plugin,
    Setting,
    TerminalExistsError,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalSpec,
    TmuxAttachment,
    launch_files,
)

CONNECT = 4
RETRY = 0.5
MAX_RETRY = 8.0
POLL = 0.15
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
ERRORS = {
    "unreachable": PlaceUnreachableError,
    "file": FileNotFoundError,
    "exists": TerminalExistsError,
    "terminal": TerminalNotFoundError,
}
HOSTS = Setting(
    name="hosts",
    value_type=str,
    default="[]",
    label="SSH places",
    description='JSON list of {"id", "name", "host", optional "folder"}. Applies on restart '
    "or after disabling and enabling SSH places.",
)


class Host(ApiModel):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
    name: Annotated[str, StringConstraints(pattern=r"^[^\n\r]*\S[^\n\r]*$", max_length=200)]
    host: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$")]
    folder: str | None = None


async def stop(process: asyncio.subprocess.Process) -> None:
    if process.stdin is not None:
        process.stdin.close()
    try:
        async with asyncio.timeout(2):
            await process.wait()
    except TimeoutError:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


class Transport:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        if process.stdin is None or process.stdout is None or process.stderr is None:
            raise ValueError("the SSH worker needs three pipes")
        self.process, self.stdin, self.stdout = process, process.stdin, process.stdout
        self.stderr = asyncio.create_task(self._errors(process.stderr))
        self.ready: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self.pending = {0: self.ready}
        self.ids = count(1)
        self.failure: str | None = None
        self.reader = asyncio.create_task(self._read())

    @staticmethod
    async def _errors(stream: asyncio.StreamReader) -> str:
        tail = b""
        while chunk := await stream.read(4096):
            tail = (tail + chunk)[-8192:]
        return tail.decode(errors="replace").strip()

    async def _read(self) -> None:
        try:
            while line := await self.stdout.readline():
                id, kind, value = json.loads(line)
                if (future := self.pending.pop(id, None)) is not None and not future.done():
                    if kind == "ok":
                        future.set_result(value)
                    else:
                        future.set_exception(ERRORS.get(kind, PlaceError)(value))
            self.failure = await self.stderr or "the SSH connection closed"
        except (ValueError, TypeError) as error:
            self.failure = f"invalid reply from the SSH computer: {error}"
            self.stdin.close()
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(PlaceUnreachableError(self.failure or "SSH closed"))
            self.pending.clear()

    def _send(self, id: int, operation: str, args: tuple[object, ...]) -> None:
        self.stdin.write(json.dumps([id, operation, args], separators=(",", ":")).encode() + b"\n")

    async def ask(self, operation: str, *args: object) -> Any:
        if self.failure is not None:
            raise PlaceUnreachableError(self.failure)
        id = next(self.ids)
        future = self.pending[id] = asyncio.get_running_loop().create_future()
        try:
            self._send(id, operation, args)
            await self.stdin.drain()
            return await future
        except (BrokenPipeError, ConnectionResetError) as error:
            self.failure = self.failure or "the SSH connection closed"
            raise PlaceUnreachableError(self.failure) from error
        finally:
            if self.pending.pop(id, None) is not None:
                future.cancel()
                if not self.stdin.is_closing():
                    self._send(id, "cancel", ())
            elif not future.cancelled():
                # The reader can finish the reply while drain fails or is cancelled.
                future.exception()

    async def close(self) -> None:
        await stop(self.process)
        await self.reader


@dataclass
class Control:
    transport: Transport
    handle: str
    buffer: bytes = b""

    async def readline(self) -> bytes:
        while b"\n" not in self.buffer:
            chunk = base64.b64decode(await self.transport.ask("output", self.handle))
            if not chunk:
                line, self.buffer = self.buffer, b""
                return line
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return line + b"\n"

    async def write(self, data: bytes) -> None:
        await self.transport.ask("input", self.handle, base64.b64encode(data).decode())

    async def close(self) -> None:
        with anyio.CancelScope(shield=True), suppress(PlaceUnreachableError):
            await self.transport.ask("detach", self.handle)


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

    async def send(self, data: bytes) -> None:
        await (await self.open()).send(data)

    async def resize(self, width: int, height: int) -> None:
        await (await self.open()).resize(width, height)

    async def close(self) -> None:
        if self.control is not None:
            await self.control.close()


class SshPlace:
    credential_scope = "remote"
    receives_login = True

    def __init__(
        self, host: Host, identity: str, worker: bytes, report: Callable[[str, PlaceState], None]
    ) -> None:
        self.host = host
        self.root = sha256(f"{identity}:{host.id}:{host.host}".encode()).hexdigest()[:32]
        self.worker = worker
        self.transport: Transport | None = None
        self.lock = asyncio.Lock()
        self.failed_until = 0.0
        self.delay = RETRY
        self.health = PlaceState(reachable=False, reason="the SSH connection has not opened")
        self.report = report
        self.monitor: asyncio.Task[None] | None = None
        self.closed = False

    @property
    def id(self) -> str:
        return f"ssh-{self.host.id}"

    @property
    def name(self) -> str:
        return self.host.name

    async def _open(self) -> Transport:
        python = shlex.join(
            ["python3", "-I", "-u", "-X", "utf8", "-c", BOOT, self.root, self.host.folder or ""]
        )
        command = (
            "command -v python3 >/dev/null || "
            "{ echo 'python3 is not installed on the SSH computer' >&2; exit 127; }; exec " + python
        )
        try:
            process = await asyncio.create_subprocess_exec(
                "ssh",
                *SSH_OPTIONS,
                "--",
                self.host.host,
                "sh",
                "-c",
                shlex.quote(command),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=1 << 27,
            )
        except FileNotFoundError as error:
            raise PlaceUnreachableError("ssh is not installed on the kernel computer") from error
        transport = Transport(process)
        try:
            transport.stdin.write(self.worker)
            async with asyncio.timeout(CONNECT):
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
            if self.closed:
                raise PlaceUnreachableError("the SSH place is closed")
            if self.monitor is None:
                self.monitor = asyncio.create_task(self._monitor())
            current = self.transport
            if current is not None and current.failure is None:
                return current
            clock = asyncio.get_running_loop().time
            if clock() < self.failed_until:
                raise PlaceUnreachableError(self.health.reason)
            if current is not None:
                reason = f"reconnecting to the SSH computer ({current.failure})"
                self._report(PlaceState(reachable=False, reason=reason))
                await current.close()
                self.transport = None
            try:
                self.transport = await self._open()
            except PlaceUnreachableError as error:
                self.failed_until = clock() + self.delay
                self.delay = min(self.delay * 2, MAX_RETRY)
                self._report(PlaceState(reachable=False, reason=str(error)))
                raise
            self.delay = RETRY
            self._report(PlaceState(reachable=True))
            return self.transport

    def _report(self, state: PlaceState) -> None:
        if state != self.health:
            self.health = state
            self.report(self.id, state)

    async def _monitor(self) -> None:
        while not self.closed:
            try:
                transport = await self.connect()
                await asyncio.shield(transport.reader)
                if self.transport is transport:
                    self._report(PlaceState(reachable=False, reason=transport.failure))
            except PlaceUnreachableError:
                pass
            await asyncio.sleep(RETRY)

    async def close(self) -> None:
        self.closed = True
        self._report(PlaceState(reachable=False, reason="the SSH place is closed"))
        try:
            if (monitor := self.monitor) is not None:
                monitor.cancel()
                await asyncio.wait((monitor,))
                if not monitor.cancelled():
                    monitor.result()
        finally:
            async with self.lock:
                if self.transport is not None:
                    await self.transport.close()
                    self.transport = None

    async def state(self) -> PlaceState:
        if self.transport is not None and (failure := self.transport.failure) is not None:
            return PlaceState(reachable=False, reason=failure)
        if self.lock.locked() and (self.transport is None or self.transport.failure is not None):
            reason = self.health.reason
            return PlaceState(
                reachable=False, reason=f"reconnecting to the SSH computer ({reason})"
            )
        try:
            await self.connect()
        except PlaceUnreachableError as error:
            return PlaceState(reachable=False, reason=str(error))
        return PlaceState(reachable=True)

    async def ask(self, operation: str, *args: object) -> Any:
        return await (await self.connect()).ask(operation, *args)

    async def start(self, spec: TerminalSpec) -> TerminalInfo:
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
        return TerminalInfo(spec.name, alive=True, width=spec.width, height=spec.height, pid=pid)

    async def terminals(self) -> list[TerminalInfo]:
        listing = await self.ask("terminals")
        return [
            TerminalInfo(name, dead != "1", int(width), int(height), int(pid))
            for name, dead, width, height, pid in sorted(listing)
        ]

    @asynccontextmanager
    async def _attach(self, name: str) -> AsyncIterator[Attachment]:
        launch_files(name, {}, ())
        attachment = SshAttachment(self, name)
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

    async def read_file(self, path: str) -> bytes:
        return base64.b64decode(await self.ask("read", path))

    async def follow(self, path: str, *, from_start: bool = False) -> AsyncIterator[bytes]:
        cursor: tuple[list[int] | None, int, str] = (None, 0, "")
        pending, tail = b"", not from_start
        while not self.closed:
            try:
                result = await self.ask("follow", path, cursor, tail)
            except PlaceUnreachableError:
                await asyncio.sleep(RETRY)
                continue
            tail = False
            if result is not None:
                identity, offset, anchor, reset, encoded = result
                cursor = identity, offset, anchor
                if reset:
                    pending = b""
                if encoded:
                    *lines, pending = (pending + base64.b64decode(encoded)).split(b"\n")
                    for line in lines:
                        yield line + b"\n"
                    continue
            await asyncio.sleep(POLL)


def identity(folder: Path | None) -> str:
    if folder is None:
        return uuid4().hex
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "machine-id"
    try:
        with path.open("x", encoding="ascii") as file:
            file.write(uuid4().hex)
    except FileExistsError:
        pass
    return path.read_text(encoding="ascii")


async def setup(plugin: Plugin) -> None:
    setting = plugin.setting(HOSTS)
    hosts = TypeAdapter(list[Host]).validate_json(plugin.value(setting))
    if len({host.id for host in hosts}) != len(hosts):
        raise ValueError("SSH place IDs must be unique")
    if not hosts:
        return
    path = Path(__file__).parents[2] / "remote" / "ssh_place.py"
    source = await anyio.to_thread.run_sync(path.read_bytes)
    key = await anyio.to_thread.run_sync(partial(identity, plugin.data))
    for host in hosts:
        place = SshPlace(host, key, source.hex().encode() + b"\n", plugin.place_changed)
        plugin.contribute(PLACES, place)
        plugin.on_close(place.close)

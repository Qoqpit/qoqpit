"""The SSH place's worker. It runs from stdin with the far computer's Python."""

import asyncio
import base64
import json
import locale
import os
import shlex
import shutil
import signal
import socket
import struct
import sys
from collections.abc import Coroutine, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext, suppress
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

CHUNK = 1 << 16
FRAME = 1 << 27
TMUX = ("tmux", "-u", "-f", "/dev/null", "-S", "tmux.sock")
LIST = "#{session_name}\t#{pane_dead}\t#{window_width}\t#{window_height}\t#{pane_pid}"
GONE = ("error connecting to tmux.sock (No such file or directory)", "no current target")
HANDOVER_TIME = 5
DRAIN = 0.1
FOLLOW_WAIT = 20.0
FOLLOW_POLL = 0.15
PEER = struct.Struct("iII")
EXEC = (
    "import base64, json, os, runpy, socket, sys\n"
    "command, environment, witness = json.loads(base64.b64decode(sys.argv[1]))\n"
    "os.environ.update(environment)\n"
    "if len(sys.argv) > 2:\n"
    "    try:\n"
    "        with socket.socket(socket.AF_UNIX) as channel:\n"
    "            channel.settimeout(8)\n"
    "            channel.connect(sys.argv[2])\n"
    "            with channel.makefile('rb') as stream:\n"
    "                os.environ.update(json.load(stream))\n"
    "    except (OSError, ValueError):\n"
    "        sys.exit('Could not receive the private launch environment.')\n"
    "    if witness:\n"
    "        runpy.run_path(witness)\n"
    "os.execvp(command[0], command)\n"
)

FollowCursor = tuple[list[int] | None, int, str]
FollowSlice = tuple[list[int], int, str, bool, str]


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def environment() -> dict[str, str]:
    excluded = {"TMUX", "TMUX_PANE", "LC_ALL", "LC_CTYPE", "QOQPIT_TERMINAL_OWNER"}
    return {key: value for key, value in os.environ.items() if key not in excluded} | {
        "LANG": "C.UTF-8",
        "PATH": f"{Path.home() / '.local/bin'}{os.pathsep}{os.environ.get('PATH', os.defpath)}",
    }


class CommandStreams(asyncio.subprocess.SubprocessStreamProtocol):
    """Track process exit independently of EOF on the worker's pipes."""

    def __init__(self, limit: int, loop: asyncio.AbstractEventLoop) -> None:
        super().__init__(limit=limit, loop=loop)
        self.reaped = asyncio.Event()
        self.closed = asyncio.Event()

    def process_exited(self) -> None:
        super().process_exited()
        self.reaped.set()

    def connection_lost(self, exc: Exception | None) -> None:
        super().connection_lost(exc)
        self.closed.set()


class Command(asyncio.subprocess.Process):
    def __init__(
        self,
        transport: asyncio.SubprocessTransport,
        streams: CommandStreams,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        super().__init__(transport, streams, loop)
        self.transport, self.streams = transport, streams


async def spawn_command(argv: Sequence[str], folder: Path, *, attach: bool = False) -> Command:
    loop = asyncio.get_running_loop()
    streams = CommandStreams(CHUNK, loop)
    transport, _ = await loop.subprocess_exec(
        lambda: streams,
        *argv,
        cwd=folder,
        env=environment(),
        stdin=asyncio.subprocess.PIPE if attach else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL if attach else asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    return Command(transport, streams, loop)


async def stop(process: Command) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        await process.streams.reaped.wait()
        with suppress(TimeoutError):
            async with asyncio.timeout(DRAIN):
                await process.communicate()
    finally:
        process.transport.close()
    await process.streams.closed.wait()


async def finish_command(
    cleanup: Coroutine[object, object, None], *, cancelling: bool = False
) -> None:
    """Finish cleanup even if the request is cancelled again."""
    stopped = asyncio.create_task(cleanup)
    cancellation = None
    while not stopped.done():
        try:
            await asyncio.shield(stopped)
        except asyncio.CancelledError as error:
            cancellation = cancellation or error
    stopped.result()
    if cancellation is not None and not cancelling:
        raise cancellation


async def start_command(spawn: Coroutine[object, object, Command]) -> Command:
    starting = asyncio.create_task(spawn)
    try:
        return await asyncio.shield(starting)
    except asyncio.CancelledError:

        async def stop_starting() -> None:
            with suppress(OSError):
                await stop(await starting)

        await finish_command(stop_starting(), cancelling=True)
        raise


async def run(argv: Sequence[str], folder: Path, limit: float) -> tuple[int | None, str, str, bool]:
    process = await start_command(spawn_command(argv, folder))
    try:
        async with asyncio.timeout(limit):
            output, error = await process.communicate()
    except TimeoutError:
        await finish_command(stop(process))
        return None, "", "", True
    except asyncio.CancelledError:
        await finish_command(stop(process), cancelling=True)
        raise
    return process.returncode, b64(output), b64(error), False


class WorkerError(Exception):
    def __init__(self, kind: str, reason: str) -> None:
        self.kind, self.reason = kind, reason


@contextmanager
def private_socket() -> Iterator[tuple[socket.socket, str]]:
    if not hasattr(socket, "SO_PEERCRED"):
        raise WorkerError("place", "the SSH computer cannot verify a private launch socket's peer")
    try:
        with (
            TemporaryDirectory(prefix="qoqpit-ssh-") as folder,
            socket.socket(socket.AF_UNIX) as listener,
        ):
            path = Path(folder) / "handover.sock"
            listener.bind(str(path))
            path.chmod(0o600)
            listener.listen(1)
            listener.setblocking(False)  # noqa: FBT003 - the socket API takes its flag positionally
            yield listener, str(path)
    except OSError:
        raise WorkerError(
            "place", "the SSH computer could not use an owner-only launch socket"
        ) from None


async def hand_over(listener: socket.socket, pid: int, secrets: Mapping[str, str]) -> None:
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(HANDOVER_TIME):
            connection, _ = await loop.sock_accept(listener)
            with connection:
                peer, uid, _ = PEER.unpack(
                    connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, PEER.size)
                )
                if (peer, uid) != (pid, os.geteuid()):
                    raise WorkerError(
                        "place", "the private launch socket did not reach the harness process"
                    )
                await loop.sock_sendall(connection, json.dumps(dict(secrets)).encode())
    except TimeoutError:
        raise WorkerError(
            "place", "the harness did not take its private environment in time"
        ) from None


class Worker:
    def __init__(self, root: Path, folder: str | None) -> None:
        self.root = root
        self.folder = Path(folder or "~").expanduser().resolve()
        self.clients: dict[str, Command] = {}
        self.first: dict[str, str] = {}  # What a terminal client said on joining.
        self.switching = asyncio.Lock()  # tmux 3.6a dies if one client joins as one leaves.

    def check(self) -> None:
        if shutil.which("tmux") is None:
            raise WorkerError("unreachable", "tmux is not installed on the SSH computer")
        try:
            locale.setlocale(locale.LC_CTYPE, "C.UTF-8")
        except locale.Error as error:
            raise WorkerError("unreachable", "the C.UTF-8 locale is not installed") from error
        if not self.folder.is_dir():
            raise WorkerError("unreachable", f"starting folder does not exist: {self.folder}")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def workdir(self, folder: str | None) -> Path:
        return self.folder / Path(folder or ".").expanduser()

    def worktree_root(self) -> str:
        (folder := self.root / "worktrees").mkdir(mode=0o700, exist_ok=True)
        return str(folder.resolve())

    async def tmux(self, *args: str) -> str:
        code, stdout, stderr, _ = await run([*TMUX, *args], self.root, 3)
        if code != 0:
            raise WorkerError("tmux", base64.b64decode(stderr).decode(errors="replace").strip())
        return base64.b64decode(stdout).decode()

    async def start(self, spec: dict[str, Any]) -> int:
        command = spec["command"]
        env = {"PATH": environment()["PATH"], **spec["environment"]}
        if not (folder := self.workdir(spec["folder"])).is_dir():
            raise WorkerError("missing_folder", str(folder))
        executable = str(folder / command[0]) if "/" in command[0] else command[0]
        if shutil.which(executable, path=env["PATH"]) is None:
            raise WorkerError("missing_program", command[0])
        payload = b64(json.dumps([command, env, spec.get("witness")]).encode())
        launch = "exec " + shlex.join([sys.executable, "-I", "-c", EXEC, payload])
        if spec.get("secrets") or (spec.get("witness") and hasattr(socket, "SO_PEERCRED")):
            return await self.start_private(spec, folder, launch)
        return await self.start_terminal(spec, folder, launch)

    async def start_private(self, spec: dict[str, Any], folder: Path, launch: str) -> int:
        with private_socket() as (listener, path):
            launch = f"{launch} {shlex.quote(path)}"
            opening = asyncio.create_task(self.start_terminal(spec, folder, launch))
            try:
                pid = await asyncio.shield(opening)
                await hand_over(listener, pid, spec.get("secrets", {}))
            except BaseException:
                with suppress(WorkerError, OSError):
                    await opening
                    if not spec.get("witness"):
                        await self.end(spec["name"])
                raise
            return pid

    async def start_terminal(self, spec: dict[str, Any], folder: Path, launch: str) -> int:
        name = spec["name"]
        set_option = (";", "set-option", "-w", "-t", f"={name}:")
        try:
            pid = await self.tmux(
                *("new-session", "-d", "-P", "-F", "#{pane_pid}", "-s", name),
                *("-x", str(spec["width"]), "-y", str(spec["height"]), "-c", str(folder)),
                *(("-e", "QOQPIT_TERMINAL_OWNER=" + spec["owner"]) if spec.get("owner") else ()),
                launch,
                *(*set_option, "remain-on-exit", "on", *set_option, "remain-on-exit-format", ""),
                *(*set_option, "window-size", "manual"),
            )
        except WorkerError as error:
            if "duplicate session" in error.reason:
                raise WorkerError("exists", name) from None
            raise
        return int(pid)

    async def terminals(self) -> list[list[str]]:
        try:
            listing = await self.tmux("list-panes", "-a", "-F", LIST)
        except WorkerError as error:
            if error.reason in GONE or "no server running" in error.reason:
                return []
            raise
        return [line.split("\t") for line in listing.splitlines()]

    async def end(self, name: str) -> None:
        try:
            await self.tmux("kill-session", "-t", f"={name}")
            await asyncio.sleep(DRAIN)  # Its clients leave before another joins.
        except WorkerError as error:
            if error.reason in GONE or "session" in error.reason or "server" in error.reason:
                raise WorkerError("terminal", name) from None
            raise

    async def attach(self, handle: str, name: str) -> None:
        if name not in {terminal[0] for terminal in await self.terminals()}:
            raise WorkerError("terminal", name)
        command = [*TMUX, "-C", "attach-session", "-t", f"={name}"]
        self.clients[handle] = await start_command(spawn_command(command, self.root, attach=True))
        with suppress(TimeoutError):  # Its first words say that tmux has taken it in.
            self.first[handle] = await asyncio.wait_for(self.output(handle), 2)

    async def input(self, handle: str, data: str) -> None:
        if (client := self.client(handle)).stdin is not None:
            try:
                client.stdin.write(base64.b64decode(data))
                await client.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                raise WorkerError("terminal", "the terminal attachment ended") from None

    async def output(self, handle: str) -> str:
        stream = self.client(handle).stdout
        return self.first.pop(handle, "") or (
            "" if stream is None else b64(await stream.read(CHUNK))
        )

    def client(self, handle: str) -> Command:
        if (client := self.clients.get(handle)) is None:
            raise WorkerError("terminal", "the terminal attachment ended")
        return client

    async def detach(self, handle: str) -> None:
        if (client := self.clients.pop(handle, None)) is not None:
            if client.stdin is not None:
                client.stdin.close()
            try:
                async with asyncio.timeout(2):
                    await client.communicate()
            except TimeoutError:
                await finish_command(stop(client))
            except asyncio.CancelledError:
                await finish_command(stop(client), cancelling=True)
                raise

    async def close(self) -> None:
        clients = list(self.clients.values())
        self.clients.clear()
        await asyncio.gather(*(finish_command(stop(client)) for client in clients))

    def prepare(self, launch: str, files: dict[str, tuple[str, int]]) -> str:
        folder = self.root / "launches" / launch
        self.discard(launch)
        folder.mkdir(mode=0o700, parents=True)
        for name, (content, mode) in files.items():
            (path := folder / name).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("xb") as file:
                os.fchmod(file.fileno(), mode)
                file.write(base64.b64decode(content))
        return str(folder)

    def discard(self, launch: str) -> None:
        with suppress(FileNotFoundError):
            shutil.rmtree(self.root / "launches" / launch)

    @staticmethod
    def read_follow(path: str, cursor: FollowCursor, *, tail: bool) -> FollowSlice | None:
        try:
            with Path(path).open("rb") as file:
                stat = os.fstat(file.fileno())
                identity = [stat.st_dev, stat.st_ino]
                earlier, offset, anchor = cursor
                reset = earlier != identity or offset > stat.st_size
                if not reset and anchor:
                    file.seek(offset - len(old := base64.b64decode(anchor)))
                    reset = file.read(len(old)) != old
                start = stat.st_size if tail else (0 if reset else offset)
                file.seek(max(0, start - 64))
                prefix = file.read(min(start, 64))
                if tail:
                    return identity, start, b64(prefix), reset, ""
                data = file.read(CHUNK)
                return identity, file.tell(), b64((prefix + data)[-64:]), reset, b64(data)
        except FileNotFoundError:
            return None

    async def follow(self, path: str, cursor: FollowCursor, *, tail: bool) -> FollowSlice | None:
        if tail:  # Acknowledge the cursor before a drop can interrupt the wait.
            return await asyncio.to_thread(self.read_follow, path, cursor, tail=True)
        clock = asyncio.get_running_loop().time
        deadline = clock() + FOLLOW_WAIT
        reset = False
        while True:
            result = await asyncio.to_thread(self.read_follow, path, cursor, tail=False)
            remaining = deadline - clock()
            if result is not None:
                identity, offset, anchor, changed, data = result
                reset = reset or changed
                if data or remaining <= 0 or (changed and cursor[0] is not None):
                    return identity, offset, anchor, reset, data
                cursor = identity, offset, anchor
            elif remaining <= 0:
                return None
            await asyncio.sleep(min(FOLLOW_POLL, remaining))

    async def action(self, operation: str, args: list[Any]) -> Any:
        if operation == "ping":
            return None
        if operation == "run":
            return await run(args[0], self.workdir(args[1]), args[2])
        if operation == "read":
            return b64(await asyncio.to_thread(Path(args[0]).read_bytes))
        if operation == "follow":
            return await self.follow(args[0], args[1], tail=args[2])
        if operation in {"prepare", "discard", "worktree_root"}:
            return await asyncio.to_thread(getattr(self, operation), *args)
        one_at_a_time = operation in {"attach", "detach", "end"}
        async with self.switching if one_at_a_time else nullcontext():
            return await getattr(self, operation)(*args)


class Channel:
    def __init__(self, worker: Worker, writer: asyncio.StreamWriter) -> None:
        self.worker, self.writer = worker, writer
        self.tasks: dict[int, asyncio.Task[None]] = {}

    async def send(self, id: int, kind: str, data: object) -> None:
        self.writer.write(json.dumps([id, kind, data], separators=(",", ":")).encode() + b"\n")
        await self.writer.drain()

    async def answer(self, id: int, operation: str, args: list[Any]) -> None:
        try:
            result = await self.worker.action(operation, args)
        except WorkerError as error:
            await self.send(id, error.kind, error.reason)
        except (FileNotFoundError, ProcessLookupError) as error:
            await self.send(id, "file", str(error.filename or error))
        except (OSError, ValueError) as error:
            await self.send(id, "place", str(error))
        else:
            await self.send(id, "ok", result)

    async def serve(self, stdin: asyncio.StreamReader) -> None:
        try:
            self.worker.check()
        except (WorkerError, OSError) as error:
            await self.send(0, "unreachable", getattr(error, "reason", str(error)))
            return
        await self.send(0, "ok", hasattr(socket, "SO_PEERCRED"))
        try:
            async with asyncio.TaskGroup() as group:
                try:
                    await self.receive(stdin, group)
                finally:
                    for task in self.tasks.values():
                        task.cancel()
        finally:
            await self.worker.close()

    async def receive(self, stdin: asyncio.StreamReader, group: asyncio.TaskGroup) -> None:
        while frame := await stdin.readline():
            id, operation, args = json.loads(frame)
            if operation == "cancel":
                if (task := self.tasks.get(id)) is not None:
                    task.cancel()
                if args:
                    group.create_task(self.acknowledge_cancel(args[0], task))
            else:
                task = group.create_task(self.answer(id, operation, args))
                self.tasks[id] = task
                task.add_done_callback(partial(self.tasks.pop, id))

    async def acknowledge_cancel(self, id: int, task: asyncio.Task[None] | None) -> None:
        if task is not None:
            await asyncio.wait((task,))
        await self.send(id, "ok", None)


async def main() -> None:
    os.umask(0o077)
    loop = asyncio.get_running_loop()
    stdin = asyncio.StreamReader(limit=FRAME)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stdin), sys.stdin.buffer)
    transport, protocol = await loop.connect_write_pipe(
        asyncio.streams.FlowControlMixin, sys.stdout.buffer
    )
    writer = asyncio.StreamWriter(transport, protocol, None, loop)
    worker = Worker(Path.home() / ".local/share/qoqpit/ssh" / sys.argv[1], sys.argv[2] or None)
    task = asyncio.create_task(Channel(worker, writer).serve(stdin))
    for signum in (signal.SIGHUP, signal.SIGTERM):
        loop.add_signal_handler(signum, task.cancel)
    with suppress(asyncio.CancelledError, BrokenPipeError, ConnectionResetError):
        await task


if __name__ == "__main__":
    asyncio.run(main())

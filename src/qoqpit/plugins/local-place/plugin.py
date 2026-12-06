"""The local place: the computer the kernel runs on.

Terminals are tmux sessions on a socket of the plugin's own, so they outlive the
kernel and a person can attach to one from their own terminal:

    cd <data>/plugin-data/local-place && tmux -u -S tmux.sock attach -t =<name>

Every tmux call uses that socket, UTF-8 (`-u`) and exact names (`=name`). It runs in
the socket's folder and names the socket relatively, since a socket's full path may
be longer than the system allows. Each launch's files go to `launches/<launch>/`.

A terminal's secrets are not given to tmux: they wait in a file of `secrets/`, the
owner's alone, which a short Python step before the command reads and removes, then
becomes the command with them in its environment. Only the file's path is on the
command line. Ending a terminal removes a file its command never took.

A terminal's window keeps its pane when the command ends (`remain-on-exit`) and writes
no message then (`remain-on-exit-format` empty), since tmux would scroll the screen up
a line for it. Both are set on the window in the command that creates it, so they hold
before tmux can see a command end and whatever the person's tmux configuration says.
"""

import asyncio
import json
import os
import shlex
import shutil
import signal
import sys
from collections.abc import AsyncGenerator, AsyncIterator, Collection, Coroutine, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

import anyio

from qoqpit.plugin_api import (
    PLACES,
    Attachment,
    CommandResult,
    FileLine,
    LineBuffer,
    PlaceState,
    PlaceUnreachableError,
    Plugin,
    TerminalExistsError,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalSpec,
    TmuxAttachment,
    TmuxError,
    launch_files,
    line_bytes,
)

TMUX = ("tmux", "-u", "-S", "tmux.sock")
POLL = 0.1
READ = 1 << 20
DRAIN = 0.1
HAND_OVER = (
    "import json, os, sys\n"
    "try:\n"
    "    with open(sys.argv[1], encoding='utf-8') as file:\n"
    "        secrets = json.load(file)\n"
    "finally:\n"
    "    os.unlink(sys.argv[1])\n"
    "os.environ.update(secrets)\n"
    "os.execvp(sys.argv[2], sys.argv[2:])\n"
)
"""Run before a terminal's command when it has secrets: read them from their file,
remove it, and become the command with them in its environment."""
SECRETS = "secrets"
"""The folder of the secrets handed to terminals' commands, each until it takes them."""


def environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in ("TMUX", "TMUX_PANE")}
    if "UTF-8" not in env.get("LANG", "").upper():
        env["LANG"] = "C.UTF-8"
    return env


class CommandStreams(asyncio.subprocess.SubprocessStreamProtocol):
    """Track reaping separately from the stream protocol's pipe cleanup."""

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


async def spawn_command(*command: str, limit: int = 1 << 16, **options: Any) -> Command:
    loop = asyncio.get_running_loop()
    streams = CommandStreams(limit, loop)
    inherited = {"stdin": None, "stdout": None, "stderr": None} | options
    transport, _ = await loop.subprocess_exec(lambda: streams, *command, **inherited)
    return Command(transport, streams, loop)


async def stop_command(process: Command, *, group: bool = False) -> None:
    with suppress(ProcessLookupError):
        if group:
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    try:
        await process.streams.reaped.wait()
        with anyio.move_on_after(DRAIN):
            await process.communicate()
    finally:
        process.transport.close()
    await process.streams.closed.wait()


async def finish_command(
    cleanup: Coroutine[object, object, None], *, cancelling: bool = False
) -> None:
    """Keep cleanup running even if the caller's task is cancelled again."""
    stopped = asyncio.create_task(cleanup)
    cancellation = None
    with anyio.CancelScope(shield=True):
        while not stopped.done():
            try:
                await asyncio.shield(stopped)
            except asyncio.CancelledError as error:
                cancellation = cancellation or error
        stopped.result()
    if cancellation is not None and not cancelling:
        raise cancellation


async def start_command(
    spawn: Coroutine[object, object, Command], *, group: bool = False
) -> Command:
    starting = asyncio.create_task(spawn)
    try:
        return await asyncio.shield(starting)
    except asyncio.CancelledError:

        async def stop_starting() -> None:
            with suppress(OSError):
                await stop_command(await starting, group=group)

        await finish_command(stop_starting(), cancelling=True)
        raise


async def close_attachment(process: Command) -> None:
    if process.stdin is not None:
        process.stdin.close()
    try:
        with anyio.CancelScope(shield=True):
            async with asyncio.timeout(2):
                await process.communicate()
    except TimeoutError:
        await finish_command(stop_command(process))
    except asyncio.CancelledError:
        await finish_command(stop_command(process), cancelling=True)
        raise


class LocalPlace:
    credential_scope = "local"

    def __init__(self, folder: Path | None) -> None:
        self.folder = folder
        """The plugin's folder of the data directory: the tmux socket and the launches."""
        self._folder_made = False

    @property
    def id(self) -> str:
        return "local"

    @property
    def name(self) -> str:
        return "This computer"

    async def state(self) -> PlaceState:
        if self.folder is None:
            return PlaceState(
                reachable=False, reason="the kernel has no data directory for the tmux socket"
            )
        if shutil.which("tmux") is None:
            return PlaceState(reachable=False, reason="tmux is not installed")
        return PlaceState(reachable=True)

    async def _folder(self) -> Path:
        if self.folder is None or shutil.which("tmux") is None:
            raise PlaceUnreachableError("tmux or the data directory is missing")
        if not self._folder_made:
            made = partial(self.folder.mkdir, mode=0o700, parents=True, exist_ok=True)
            await anyio.to_thread.run_sync(made)
            self._folder_made = True
        return self.folder

    async def _tmux(self, *arguments: str) -> str:
        process = await start_command(
            spawn_command(
                *TMUX,
                *arguments,
                cwd=await self._folder(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=environment(),
            )
        )
        try:
            stdout, stderr = await process.communicate()
        except asyncio.CancelledError:
            await finish_command(stop_command(process), cancelling=True)
            raise
        if process.returncode != 0:
            raise TmuxError(stderr.decode(errors="replace").strip())
        return stdout.decode()

    async def start(self, spec: TerminalSpec) -> TerminalInfo:
        options = [f"-e{key}={value}" for key, value in spec.environment.items()]
        options += ["-c", spec.folder or str(Path.home())]
        window = ("set-option", "-w", "-t", f"={spec.name}:")
        command, secrets = list(spec.command), None
        if spec.secrets:
            folder = await self._folder()
            secrets = await anyio.to_thread.run_sync(_hand_over, folder, spec.name, spec.secrets)
            command = [sys.executable, "-I", "-c", HAND_OVER, str(secrets), *command]
        try:
            pid = await self._tmux(
                *("new-session", "-d", "-P", "-F", "#{pane_pid}", "-s", spec.name),
                *("-x", str(spec.width), "-y", str(spec.height), *options),
                *(shlex.join(command), ";"),
                *(*window, "remain-on-exit", "on", ";"),
                *(*window, "remain-on-exit-format", "", ";"),
                *(*window, "window-size", "manual"),
            )
        except BaseException as failure:
            if secrets is not None:
                secrets.unlink(missing_ok=True)
            if isinstance(failure, TmuxError) and "duplicate session" in str(failure):
                raise TerminalExistsError(spec.name) from None
            raise
        return TerminalInfo(
            spec.name, alive=True, width=spec.width, height=spec.height, pid=int(pid)
        )

    async def terminals(self) -> list[TerminalInfo]:
        form = "#{session_name}\t#{pane_dead}\t#{window_width}\t#{window_height}\t#{pane_pid}"
        try:
            listing = await self._tmux("list-panes", "-a", "-F", form)
        except TmuxError as failure:
            if "no server running" in str(failure) or "error connecting" in str(failure):
                return []
            raise
        terminals = []
        for line in listing.splitlines():
            name, dead, width, height, pid = line.split("\t")
            terminals.append(
                TerminalInfo(
                    name, alive=dead != "1", width=int(width), height=int(height), pid=int(pid)
                )
            )
        return sorted(terminals, key=lambda terminal: terminal.name)

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        @asynccontextmanager
        async def attached() -> AsyncIterator[Attachment]:
            if name not in [terminal.name for terminal in await self.terminals()]:
                raise TerminalNotFoundError(name)
            process = await start_command(
                spawn_command(
                    *TMUX,
                    *("-C", "attach-session", "-t", f"={name}"),
                    cwd=await self._folder(),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    env=environment(),
                    limit=1 << 24,
                )
            )
            stdin, stdout = process.stdin, process.stdout
            if stdin is None or stdout is None:
                raise ValueError("a control client needs its stdin and stdout piped")

            async def write(data: bytes) -> None:
                stdin.write(data)
                await stdin.drain()

            attachment = TmuxAttachment(stdout.readline, write, f"={name}:")
            try:
                await attachment.begin()
                yield attachment
            finally:
                await close_attachment(process)

        return attached()

    async def end(self, name: str) -> None:
        try:
            await self._tmux("kill-session", "-t", f"={name}")
        except TmuxError:
            raise TerminalNotFoundError(name) from None
        finally:
            await anyio.to_thread.run_sync(_forget_secrets, await self._folder(), name)

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        process = await start_command(
            spawn_command(
                *command,
                cwd=folder,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            ),
            group=True,
        )
        try:
            async with asyncio.timeout(time_limit):
                stdout, stderr = await process.communicate()
        except TimeoutError:
            await finish_command(stop_command(process, group=True))
            return CommandResult(None, b"", b"", timed_out=True)
        except asyncio.CancelledError:
            await finish_command(stop_command(process, group=True), cancelling=True)
            raise
        return CommandResult(process.returncode, stdout, stderr, timed_out=False)

    async def prepare(
        self, launch: str, files: Mapping[str, bytes], executable: Collection[str] = ()
    ) -> str:
        checked = launch_files(launch, files, executable)
        folder = await self._folder() / "launches" / launch
        await anyio.to_thread.run_sync(_write_launch, folder, checked)
        return str(folder)

    async def worktree_root(self) -> str:
        folder = anyio.Path(await self._folder() / "worktrees")
        await folder.mkdir(mode=0o700, exist_ok=True)
        return str(await folder.resolve())

    async def discard(self, launch: str) -> None:
        launch_files(launch, {}, ())
        folder = await self._folder() / "launches" / launch
        await anyio.to_thread.run_sync(partial(shutil.rmtree, folder, ignore_errors=True))

    async def read_file(self, path: str) -> bytes:
        return await anyio.to_thread.run_sync(Path(path).read_bytes)

    def follow(self, path: str, *, from_start: bool = False) -> AsyncIterator[bytes]:
        return line_bytes(self.follow_lines(path, from_start=from_start))

    async def follow_lines(
        self, path: str, *, from_start: bool = False
    ) -> AsyncGenerator[FileLine]:
        file = Path(path)
        identity: tuple[int, int] | None = None
        offset, buffer, tail = 0, LineBuffer(), not from_start
        while True:
            part = await anyio.to_thread.run_sync(
                partial(_read_from, file, identity, offset, tail=tail)
            )
            tail = False
            if part is not None:
                found, start, data = part
                if found != identity or start < offset:
                    buffer = LineBuffer()
                identity, offset = found, start + len(data)
                if data:
                    for line in buffer.feed(start, data):
                        yield line
                    continue
            await asyncio.sleep(POLL)


def _write_launch(folder: Path, files: dict[PurePosixPath, tuple[bytes, int]]) -> None:
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(mode=0o700, parents=True)
    for relative, (data, mode) in files.items():
        path = folder / relative
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)


def _hand_over(folder: Path, name: str, secrets: Mapping[str, str]) -> Path:
    """Write a terminal's secrets to a file of the owner's alone, for `HAND_OVER`, named
    `<terminal>.<random>.json`: a terminal's name has no dot, so the name before the
    first dot is the file's terminal. A file not written whole is removed."""
    (folder / SECRETS).mkdir(mode=0o700, exist_ok=True)
    path = folder / SECRETS / f"{name}.{uuid4().hex}.json"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(dict(secrets), file)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _forget_secrets(folder: Path, name: str) -> None:
    """Remove the secrets the terminal `name` ended before its command took them, and
    no other terminal's."""
    for path in (folder / SECRETS).glob("*.json"):
        if path.name.split(".", 1)[0] == name:
            path.unlink(missing_ok=True)


def _read_from(
    file: Path, identity: tuple[int, int] | None, offset: int, *, tail: bool
) -> tuple[tuple[int, int], int, bytes] | None:
    try:
        stat = file.stat()
        found = (stat.st_dev, stat.st_ino)
        if tail:
            offset = stat.st_size
        elif found != identity or stat.st_size < offset:
            offset = 0
        if stat.st_size == offset:
            return found, offset, b""
        with file.open("rb") as opened:
            stat = os.fstat(opened.fileno())
            if found != (stat.st_dev, stat.st_ino) or stat.st_size < offset:
                return None
            opened.seek(offset)
            return found, offset, opened.read(READ)
    except FileNotFoundError:
        return None


def setup(plugin: Plugin) -> None:
    plugin.contribute(PLACES, LocalPlace(plugin.data))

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
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from functools import partial
from pathlib import Path, PurePosixPath
from uuid import uuid4

import anyio

from qoqpit.plugin_api import (
    PLACES,
    Attachment,
    CommandResult,
    PlaceState,
    PlaceUnreachableError,
    Plugin,
    TerminalExistsError,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalSpec,
    launch_files,
)

TMUX = ("tmux", "-u", "-S", "tmux.sock")
POLL = 0.1
READ = 1 << 20
SEND = 256
"""Bytes typed by one tmux command."""
BACKSLASH = ord("\\")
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


def unescape(data: bytes) -> bytes:
    """Undo control mode's escaping, a backslash and three octal digits."""
    out, i = bytearray(), 0
    while i < len(data):
        if data[i] == BACKSLASH and data[i + 1 : i + 4].isdigit():
            out.append(int(data[i + 1 : i + 4], 8))
            i += 4
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


class TmuxError(Exception):
    pass


class TmuxAttachment:
    """A tmux control-mode client of one session: its output, and commands to it."""

    def __init__(self, process: asyncio.subprocess.Process, target: str) -> None:
        if process.stdin is None or process.stdout is None:
            raise ValueError("a control client needs its stdin and stdout piped")
        self.process = process
        self.stdin, self.stdout = process.stdin, process.stdout
        self.target = target
        self.screen: bytes | None = None
        self.ended = False

    async def _line(self) -> bytes:
        line = await self.stdout.readline()
        if not line or line.startswith(b"%exit"):
            self.ended = True
        return line.rstrip(b"\n")

    async def _block(self) -> list[bytes]:
        """Skip to the answer of this client's next command and return its lines."""
        while not self.ended:
            line = await self._line()
            if line.startswith(b"%begin") and line.endswith(b" 1"):
                lines = []
                while not self.ended and not line.startswith((b"%end", b"%error")):
                    line = await self._line()
                    lines.append(line)
                if line.startswith(b"%error"):
                    raise TmuxError(b"\n".join(lines[:-1]).decode(errors="replace"))
                return lines[:-1]
        raise TerminalNotFoundError(self.target)

    async def _command(self, command: str) -> None:
        self.stdin.write(command.encode() + b"\n")
        await self.stdin.drain()

    async def begin(self) -> None:
        await self._command(f"capture-pane -p -e -t {self.target}")
        await self._command(f"display-message -p -t {self.target} '#{{cursor_x}} #{{cursor_y}}'")
        content = await self._block()
        x, y = (int(number) for number in (await self._block())[0].split())
        self.screen = b"\x1b[H\x1b[2J" + b"\r\n".join(content) + f"\x1b[{y + 1};{x + 1}H".encode()

    async def read(self) -> bytes:
        if self.screen is not None:
            screen, self.screen = self.screen, None
            return screen
        while not self.ended:
            line = await self._line()
            if line.startswith(b"%output "):
                data = unescape(line.split(b" ", 2)[2])
                if data:
                    return data
            elif line.startswith(b"%begin"):
                while not self.ended and not line.startswith((b"%end", b"%error")):
                    line = await self._line()
        return b""

    async def send(self, data: bytes) -> None:
        for start in range(0, len(data), SEND):
            keys = " ".join(f"{byte:02x}" for byte in data[start : start + SEND])
            await self._command(f"send-keys -t {self.target} -H {keys}")

    async def resize(self, width: int, height: int) -> None:
        await self._command(f"resize-window -t {self.target} -x {width} -y {height}")


class LocalPlace:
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
        process = await asyncio.create_subprocess_exec(
            *TMUX,
            *arguments,
            cwd=await self._folder(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment(),
        )
        stdout, stderr = await process.communicate()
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
            process = await asyncio.create_subprocess_exec(
                *TMUX,
                *("-C", "attach-session", "-t", f"={name}"),
                cwd=await self._folder(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=environment(),
                limit=1 << 24,
            )
            attachment = TmuxAttachment(process, f"={name}:")
            try:
                await attachment.begin()
                yield attachment
            finally:
                if process.stdin is not None:
                    process.stdin.close()
                try:
                    async with asyncio.timeout(2):
                        await process.wait()
                except TimeoutError:
                    process.kill()
                    await process.wait()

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
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=folder,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            async with asyncio.timeout(time_limit):
                stdout, stderr = await process.communicate()
        except TimeoutError:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
            return CommandResult(None, b"", b"", timed_out=True)
        return CommandResult(process.returncode, stdout, stderr, timed_out=False)

    async def prepare(
        self, launch: str, files: Mapping[str, bytes], executable: Collection[str] = ()
    ) -> str:
        checked = launch_files(launch, files, executable)
        folder = await self._folder() / "launches" / launch
        await anyio.to_thread.run_sync(_write_launch, folder, checked)
        return str(folder)

    async def discard(self, launch: str) -> None:
        launch_files(launch, {}, ())
        folder = await self._folder() / "launches" / launch
        await anyio.to_thread.run_sync(partial(shutil.rmtree, folder, ignore_errors=True))

    async def read_file(self, path: str) -> bytes:
        return await anyio.to_thread.run_sync(Path(path).read_bytes)

    async def follow(self, path: str, *, from_start: bool = False) -> AsyncIterator[bytes]:
        file = Path(path)
        identity: tuple[int, int] | None = None
        offset, pending = 0, b""
        first = True
        while True:
            stat = await anyio.to_thread.run_sync(_stat, file)
            if stat is not None:
                found = (stat.st_dev, stat.st_ino)
                if identity is None:
                    offset = 0 if from_start or not first else stat.st_size
                elif found != identity or stat.st_size < offset:
                    offset, pending = 0, b""
                identity = found
            first = False
            if stat is not None and stat.st_size > offset:
                data = await anyio.to_thread.run_sync(_read_from, file, offset)
                offset += len(data)
                *lines, pending = (pending + data).split(b"\n")
                for line in lines:
                    yield line + b"\n"
            else:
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


def _stat(file: Path) -> os.stat_result | None:
    try:
        return file.stat()
    except FileNotFoundError:
        return None


def _read_from(file: Path, offset: int) -> bytes:
    with file.open("rb") as opened:
        opened.seek(offset)
        return opened.read(READ)


def setup(plugin: Plugin) -> None:
    plugin.contribute(PLACES, LocalPlace(plugin.data))

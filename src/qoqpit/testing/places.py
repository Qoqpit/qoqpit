"""The contract tests every place of work passes, and a fake place.

An implementation runs the suite by naming itself and a way to write its files:

    class TestMyPlace(PlaceContract):
        @pytest.fixture
        def place(self) -> Place:
            return MyPlace()

        @pytest.fixture
        def files(self, tmp_path: Path) -> PlaceFiles:
            return MyFiles(tmp_path)

The suite knows only the contract.
"""

import asyncio
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Protocol

import pytest

from qoqpit.kernel.agent_kinds import ID
from qoqpit.kernel.file_lines import FileLine, LineBuffer, line_bytes
from qoqpit.kernel.input_confirmation import FILE_BOUNDARY
from qoqpit.kernel.shell_children import CHILDREN
from qoqpit.kernel.places import (
    Attachment,
    CommandResult,
    Place,
    PlaceState,
    PlaceUnreachableError,
    TerminalExistsError,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalSpec,
    launch_files,
)

CLEAR = b"\x1b[H\x1b[2J"
POLL = 0.05


@dataclass
class FakeTerminal:
    info: TerminalInfo
    screen: bytearray = field(default_factory=bytearray)
    watchers: set[asyncio.Queue[bytes]] = field(default_factory=set)
    capture: Callable[[bytes], bytes] = bytes
    programs: list[str] | None = field(default_factory=list)
    """What its command started and still runs, as the place's process reading tells it;
    None makes that reading fail."""

    def output(self, data: bytes) -> None:
        self.screen += data
        for watcher in self.watchers:
            watcher.put_nowait(data)


class FakeAttachment:
    def __init__(self, terminal: FakeTerminal) -> None:
        self.terminal = terminal
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.queue.put_nowait(CLEAR + terminal.capture(bytes(terminal.screen)))

    async def read(self) -> bytes:
        return await self.queue.get()

    async def send(self, data: bytes) -> None:
        self.terminal.output(data.replace(b"\r", b"\r\n"))

    async def resize(self, width: int, height: int) -> None:
        info = self.terminal.info
        self.terminal.info = TerminalInfo(info.name, info.alive, width, height, info.pid)


@dataclass
class FakeFile:
    data: bytes


class FakePlace:
    """A place in memory. Its terminals echo what is typed; `run` knows `echo`, `sleep`,
    `true`, `false` and the reading of what a terminal's process started (its terminal's
    `programs`), and keeps each command in `runs`; its files are kept in `files`,
    and a test gives it files with `write_file`, `append_file` and `replace_file`."""

    LAUNCHES = "/fake/launches"
    credential_scope = "local"

    def __init__(self, id: str = "fake", name: str = "Fake place") -> None:
        self._id, self._name = id, name
        self.reachable = PlaceState(reachable=True)
        self.terminals_by_name: dict[str, FakeTerminal] = {}
        self.files: dict[str, FakeFile] = {}
        self.modes: dict[str, int] = {}
        self.runs: list[tuple[tuple[str, ...], str | None]] = []
        """Each command run, with its folder."""
        self._pids = iter(range(1000, 1_000_000))

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    async def state(self) -> PlaceState:
        return self.reachable

    def _require_reachable(self) -> None:
        if not self.reachable.reachable:
            raise PlaceUnreachableError(self.reachable.reason or "the place is unreachable")

    async def start(self, spec: TerminalSpec) -> TerminalInfo:
        self._require_reachable()
        if spec.name in self.terminals_by_name:
            raise TerminalExistsError(spec.name)
        info = TerminalInfo(
            spec.name, alive=True, width=spec.width, height=spec.height, pid=next(self._pids)
        )
        self.terminals_by_name[spec.name] = FakeTerminal(info)
        return info

    async def terminals(self) -> list[TerminalInfo]:
        self._require_reachable()
        return [self.terminals_by_name[name].info for name in sorted(self.terminals_by_name)]

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        @asynccontextmanager
        async def attached() -> AsyncIterator[Attachment]:
            self._require_reachable()
            terminal = self.terminals_by_name.get(name)
            if terminal is None:
                raise TerminalNotFoundError(name)
            attachment = FakeAttachment(terminal)
            terminal.watchers.add(attachment.queue)
            try:
                yield attachment
            finally:
                terminal.watchers.discard(attachment.queue)

        return attached()

    async def end(self, name: str) -> None:
        self._require_reachable()
        terminal = self.terminals_by_name.pop(name, None)
        if terminal is None:
            raise TerminalNotFoundError(name)
        for watcher in terminal.watchers:
            watcher.put_nowait(b"")

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        self._require_reachable()
        self.runs.append((tuple(command), folder))
        program, *arguments = command
        if program == "python3" and arguments[:3] == ["-I", "-c", FILE_BOUNDARY]:
            file = self.files.get(arguments[3])
            output = b"missing\n" if file is None else f"0 {id(file)} {len(file.data)}\n".encode()
            return CommandResult(0, output, b"", timed_out=False)
        if program == "python3" and arguments[:3] == ["-I", "-c", CHILDREN]:
            return self._children(int(arguments[3]))
        if program == "echo":
            return CommandResult(0, (" ".join(arguments) + "\n").encode(), b"", timed_out=False)
        if program == "sleep":
            try:
                async with asyncio.timeout(time_limit):
                    await asyncio.sleep(float(arguments[0]))
            except TimeoutError:
                return CommandResult(None, b"", b"", timed_out=True)
            return CommandResult(0, b"", b"", timed_out=False)
        if program in ("true", "false"):
            return CommandResult(int(program == "false"), b"", b"", timed_out=False)
        return CommandResult(127, b"", f"{program}: not found\n".encode(), timed_out=False)

    def _children(self, pid: int) -> CommandResult:
        found = (each for each in self.terminals_by_name.values() if each.info.pid == pid)
        programs = next(found, FakeTerminal(TerminalInfo("", True, 1, 1))).programs
        if programs is None:
            return CommandResult(1, b"", b"no process reading here\n", timed_out=False)
        output = "".join(f"{name}\n" for name in sorted(programs))
        return CommandResult(0, output.encode(), b"", timed_out=False)

    def write_file(self, path: str, data: bytes) -> None:
        self.files.setdefault(path, FakeFile(b"")).data = data

    def append_file(self, path: str, data: bytes) -> None:
        self.files.setdefault(path, FakeFile(b"")).data += data

    def replace_file(self, path: str, data: bytes) -> None:
        self.files[path] = FakeFile(data)

    async def prepare(
        self, launch: str, files: Mapping[str, bytes], executable: Collection[str] = ()
    ) -> str:
        checked = launch_files(launch, files, executable)
        await self.discard(launch)
        folder = f"{self.LAUNCHES}/{launch}"
        for relative, (data, mode) in checked.items():
            self.files[f"{folder}/{relative}"] = FakeFile(data)
            self.modes[f"{folder}/{relative}"] = mode
        return folder

    async def discard(self, launch: str) -> None:
        self._require_reachable()
        launch_files(launch, {}, ())
        prefix = f"{self.LAUNCHES}/{launch}/"
        for path in [path for path in self.files if path.startswith(prefix)]:
            del self.files[path]
            self.modes.pop(path, None)

    async def read_file(self, path: str) -> bytes:
        self._require_reachable()
        file = self.files.get(path)
        if file is None:
            raise FileNotFoundError(path)
        return file.data

    def follow(self, path: str, *, from_start: bool = False) -> AsyncIterator[bytes]:
        return line_bytes(self.follow_lines(path, from_start=from_start))

    async def follow_lines(
        self, path: str, *, from_start: bool = False
    ) -> AsyncGenerator[FileLine]:
        current = self.files.get(path)
        offset = len(current.data) if current is not None and not from_start else 0
        buffer = LineBuffer()
        while True:
            self._require_reachable()
            file = self.files.get(path)
            if file is not current or (file is not None and len(file.data) < offset):
                current, offset, buffer = file, 0, LineBuffer()
            if file is not None and len(file.data) > offset:
                start = offset
                offset = len(file.data)
                for line in buffer.feed(start, file.data[start:]):
                    yield line
            await asyncio.sleep(POLL)


class PlaceFiles(Protocol):
    """How the suite changes files in a place, outside the place's own contract."""

    folder: str
    """A folder of the place where the suite may write."""

    def write(self, path: str, data: bytes) -> None: ...

    def append(self, path: str, data: bytes) -> None: ...

    def replace(self, path: str, data: bytes) -> None:
        """Put a new file at `path` in place of the old one, as a rename over it does."""
        ...


@dataclass
class FakeFiles:
    place: FakePlace
    folder: str = "/fake/files"

    def write(self, path: str, data: bytes) -> None:
        self.place.write_file(path, data)

    def append(self, path: str, data: bytes) -> None:
        self.place.append_file(path, data)

    def replace(self, path: str, data: bytes) -> None:
        self.place.replace_file(path, data)


POLISH = "Zażółć gęślą jaźń, ŻÓŁW 🙂"
STOPPED_WITHIN = 3
"""Seconds in which a command past its time limit is stopped."""
WAIT = 5.0


async def read_until(attachment: Attachment, wanted: str, seen: bytes = b"") -> bytes:
    """Read until the output, decoded, holds `wanted`; return all that was read."""
    async with asyncio.timeout(WAIT):
        while wanted not in seen.decode("utf-8", "replace"):
            chunk = await attachment.read()
            if not chunk:
                raise AssertionError(f"the terminal ended before showing {wanted!r}")
            seen += chunk
    return seen


def shape(terminal: TerminalInfo) -> tuple[str, bool, int, int]:
    return terminal.name, terminal.alive, terminal.width, terminal.height


async def next_line(lines: AsyncIterator[bytes], within: float = 1.0) -> bytes:
    async with asyncio.timeout(within):
        return await anext(lines)


class PlaceContract:
    @pytest.fixture
    def place(self) -> Place:
        raise NotImplementedError("a subclass names the implementation in this fixture")

    @pytest.fixture
    def files(self) -> PlaceFiles:
        raise NotImplementedError("a subclass names how to write the place's files")

    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"

    @pytest.mark.anyio
    async def test_follows_the_protocol(self, place: Place) -> None:
        assert isinstance(place, Place)
        assert ID.fullmatch(place.id)
        assert place.name.strip()
        assert "\n" not in place.name

    @pytest.mark.anyio
    async def test_it_is_reachable(self, place: Place) -> None:
        assert await place.state() == PlaceState(reachable=True)

    @pytest.mark.anyio
    async def test_a_started_terminal_is_listed_alive_and_its_name_taken(
        self, place: Place
    ) -> None:
        started = await place.start(TerminalSpec("one", ["cat"], width=90, height=30))

        assert shape(started) == ("one", True, 90, 30)
        assert await place.terminals() == [started]
        assert started.pid is None or started.pid > 0
        with pytest.raises(TerminalExistsError):
            await place.start(TerminalSpec("one", ["cat"]))

    @pytest.mark.anyio
    async def test_polish_letters_sent_come_back_unchanged(self, place: Place) -> None:
        await place.start(TerminalSpec("polish", ["cat"]))
        async with place.attach("polish") as attachment:
            await attachment.read()
            await attachment.send((POLISH + "\r").encode())

            assert POLISH in (await read_until(attachment, POLISH)).decode()

    @pytest.mark.anyio
    async def test_attaching_twice_shows_the_same_terminal(self, place: Place) -> None:
        await place.start(TerminalSpec("shared", ["cat"]))
        async with place.attach("shared") as first, place.attach("shared") as second:
            await first.read()
            await second.read()
            await first.send(b"typed in the first\r")

            await read_until(first, "typed in the first")
            await read_until(second, "typed in the first")
        assert [terminal.name for terminal in await place.terminals()] == ["shared"]

    @pytest.mark.anyio
    async def test_attaching_shows_what_is_already_on_the_screen(self, place: Place) -> None:
        await place.start(TerminalSpec("screen", ["cat"]))
        async with place.attach("screen") as attachment:
            await attachment.read()
            await attachment.send(b"left on screen\r")
            await read_until(attachment, "left on screen")
        async with place.attach("screen") as attachment:
            assert "left on screen" in (await attachment.read()).decode()

    @pytest.mark.anyio
    async def test_a_resize_changes_the_size(self, place: Place) -> None:
        await place.start(TerminalSpec("sized", ["cat"]))
        async with place.attach("sized") as attachment:
            await attachment.resize(120, 40)
        assert [shape(terminal) for terminal in await place.terminals()] == [
            ("sized", True, 120, 40)
        ]

    @pytest.mark.anyio
    async def test_an_ended_terminal_is_gone(self, place: Place) -> None:
        await place.start(TerminalSpec("brief", ["cat"]))
        async with place.attach("brief") as attachment:
            await attachment.read()
            await place.end("brief")
            async with asyncio.timeout(WAIT):
                while await attachment.read():
                    pass
        assert await place.terminals() == []
        with pytest.raises(TerminalNotFoundError):
            await place.end("brief")
        with pytest.raises(TerminalNotFoundError):
            async with place.attach("brief"):
                pass

    @pytest.mark.anyio
    async def test_a_command_runs_to_its_end(self, place: Place) -> None:
        assert await place.run(["echo", "hello"], time_limit=5) == CommandResult(
            0, b"hello\n", b"", timed_out=False
        )
        assert (await place.run(["false"], time_limit=5)).exit_code == 1

    @pytest.mark.anyio
    async def test_a_command_past_its_time_limit_is_stopped(self, place: Place) -> None:
        began = time.monotonic()
        result = await place.run(["sleep", "30"], time_limit=0.3)

        assert result.timed_out
        assert result.exit_code is None
        assert time.monotonic() - began < STOPPED_WITHIN

    @pytest.mark.anyio
    async def test_a_file_is_read(self, place: Place, files: PlaceFiles) -> None:
        path = f"{files.folder}/read.txt"
        files.write(path, POLISH.encode())

        assert await place.read_file(path) == POLISH.encode()
        with pytest.raises(FileNotFoundError):
            await place.read_file(f"{files.folder}/missing.txt")

    @pytest.mark.anyio
    async def test_following_a_file_returns_appended_lines_within_a_second(
        self, place: Place, files: PlaceFiles
    ) -> None:
        path = f"{files.folder}/log.jsonl"
        files.write(path, b"before\n")
        lines = place.follow(path)
        reading = asyncio.ensure_future(next_line(lines, within=2))
        await asyncio.sleep(0.2)
        files.append(path, b"first\nsec")
        assert await reading == b"first\n"
        files.append(path, b"ond\n")
        assert await next_line(lines) == b"second\n"

    @pytest.mark.anyio
    async def test_following_copes_with_truncation_and_replacement(
        self, place: Place, files: PlaceFiles
    ) -> None:
        path = f"{files.folder}/rotated.log"
        files.write(path, b"old line one\nold line two\n")
        lines = place.follow(path)
        reading = asyncio.ensure_future(next_line(lines, within=2))
        await asyncio.sleep(0.2)
        files.write(path, b"")
        await asyncio.sleep(0.2)
        files.append(path, b"after truncation\n")
        assert await reading == b"after truncation\n"

        files.replace(path, b"in the new file\n")
        assert await next_line(lines) == b"in the new file\n"

    @pytest.mark.anyio
    async def test_following_from_the_start_and_waiting_for_a_missing_file(
        self, place: Place, files: PlaceFiles
    ) -> None:
        path = f"{files.folder}/later.log"
        lines = place.follow(path, from_start=True)
        reading = asyncio.ensure_future(next_line(lines, within=2))
        await asyncio.sleep(0.2)
        files.write(path, b"one\ntwo\n")

        assert await reading == b"one\n"
        assert await next_line(lines) == b"two\n"

    @pytest.mark.anyio
    async def test_a_launch_gets_its_files_in_a_folder_of_its_own(self, place: Place) -> None:
        files = {"settings.json": b"{}", "hooks/report.sh": b"#!/bin/sh\nexit 0\n"}
        folder = await place.prepare("launch-1", files, executable=["hooks/report.sh"])
        other = await place.prepare("launch-2", {"settings.json": b"[]"})

        assert folder != other
        assert await place.read_file(f"{folder}/settings.json") == b"{}"
        assert await place.read_file(f"{folder}/hooks/report.sh") == files["hooks/report.sh"]
        assert await place.read_file(f"{other}/settings.json") == b"[]"

    @pytest.mark.anyio
    async def test_preparing_a_launch_again_replaces_its_files(self, place: Place) -> None:
        folder = await place.prepare("again", {"old.txt": b"old"})
        assert await place.prepare("again", {"new.txt": b"new"}) == folder

        assert await place.read_file(f"{folder}/new.txt") == b"new"
        with pytest.raises(FileNotFoundError):
            await place.read_file(f"{folder}/old.txt")

    @pytest.mark.anyio
    async def test_a_discarded_launch_leaves_no_files(self, place: Place) -> None:
        folder = await place.prepare("gone", {"file.txt": b"x"})
        await place.discard("gone")
        await place.discard("never-prepared")

        with pytest.raises(FileNotFoundError):
            await place.read_file(f"{folder}/file.txt")

    @pytest.mark.anyio
    @pytest.mark.parametrize("name", ["../escape.txt", "/etc/passwd", "a/../../b", "dir/"])
    async def test_a_launch_file_outside_its_folder_is_refused(
        self, place: Place, name: str
    ) -> None:
        with pytest.raises(ValueError, match="inside the launch"):
            await place.prepare("refused", {name: b"x"})
        with pytest.raises(ValueError, match="launch name"):
            await place.prepare("bad name", {"file.txt": b"x"})

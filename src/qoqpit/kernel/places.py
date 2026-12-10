"""Places of work: where terminals run and commands and files are reached.

The kernel never knows where a place is. It asks a place for terminals, commands and
files, and every place answers in the same way, local or remote. Paths are strings
in the place's own file system.
"""

import re
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Literal, Protocol, runtime_checkable

from qoqpit.kernel.kinds import Kind

MAX_SIZE = 1000
"""The most columns or rows a terminal has."""

TERMINAL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
"""A terminal's name, and a launch's."""


class PlaceError(Exception):
    pass


class PlaceUnreachableError(PlaceError):
    """The place cannot be reached now; the message says why."""


class TerminalExistsError(PlaceError):
    pass


class TerminalNotFoundError(PlaceError):
    pass


class TerminalProgramMissingError(PlaceError):
    """The place confirmed that the program was missing before creating a terminal."""


class TerminalFolderMissingError(PlaceError):
    """The place confirmed that this path was unavailable as a directory before starting."""

    def __init__(self, folder: str) -> None:
        super().__init__(f"no directory at {folder!r}")


class InputUncertainError(OSError):
    """Some input may have reached the terminal before confirmation was lost."""


@dataclass(frozen=True)
class PlaceState:
    reachable: bool
    reason: str | None = None
    """Why the place is unreachable."""
    unavailable: bool = False
    """The place cannot work on this computer as it stands, rather than being out of reach
    for a while: `reason` says why and what would change it, and a page shows it quietly."""


@dataclass(frozen=True)
class TerminalSpec:
    """A terminal to start: `command` is the program and its arguments, not a shell line."""

    name: str
    command: Sequence[str]
    folder: str | None = None
    environment: Mapping[str, str] = field(default_factory=dict)
    width: int = 80
    height: int = 24
    secrets: Mapping[str, str] = field(default_factory=dict, kw_only=True, repr=False)
    """Environment variables that reach the command's process only: the place keeps them
    in no terminal's environment, no command line and no file once the command runs."""

    launch_owner: str | None = field(default=None, kw_only=True, repr=False)
    launch_witness: str | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if not TERMINAL_NAME.fullmatch(self.name):
            raise ValueError(f"a terminal name is 1 to 64 of A-Z, a-z, 0-9, _ and -: {self.name!r}")
        if not self.command:
            raise ValueError("a terminal needs a command")
        if not (1 <= self.width <= MAX_SIZE and 1 <= self.height <= MAX_SIZE):
            raise ValueError(f"no terminal is {self.width}x{self.height}")


@dataclass(frozen=True)
class TerminalInfo:
    name: str
    alive: bool
    """Whether its command still runs; an ended command's screen stays until `end`."""
    width: int
    height: int
    pid: int | None = None
    """The process the terminal runs in the place, when the place knows it."""


@dataclass(frozen=True)
class CommandResult:
    exit_code: int | None
    """None when the command was stopped for running past its time limit."""
    stdout: bytes
    stderr: bytes
    timed_out: bool


def launch_files(
    launch: str, files: Mapping[str, bytes], executable: Collection[str]
) -> dict[PurePosixPath, tuple[bytes, int]]:
    """Check what `Place.prepare` is given; return each file's relative path, content
    and mode. Raises ValueError for a bad launch name or a path outside the folder."""
    if not TERMINAL_NAME.fullmatch(launch):
        raise ValueError(f"a launch name is 1 to 64 of A-Z, a-z, 0-9, _ and -: {launch!r}")
    unknown = set(executable) - files.keys()
    if unknown:
        raise ValueError(f"executable names files that are not given: {sorted(unknown)}")
    checked = {}
    for name, data in files.items():
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or not path.parts or name.endswith("/"):
            raise ValueError(f"{name!r} is not a file inside the launch's folder")
        checked[path] = (data, 0o700 if name in executable else 0o600)
    return checked


class TerminalScreen(bytes):
    """A complete screen that replaces the preceding output."""


class TerminalRepaint(bytes):
    """A retained pane's final screen, drawn without resetting the terminal emulator."""


@runtime_checkable
class Attachment(Protocol):
    """One view of a terminal. Two attachments to a terminal show the same terminal."""

    async def read(self) -> bytes:
        """The next output. The first read returns the current screen: a sequence that
        clears the screen, draws what it shows and places the cursor. A later
        replacement screen is marked with `TerminalScreen`. A final `TerminalRepaint`
        draws over the current screen and keeps its history. An empty read means the
        attachment ended."""
        ...

    async def send(self, data: bytes) -> None:
        """Type `data` as bytes, unchanged, and wait for acceptance. Raise
        `InputUncertainError` when input was attempted and acceptance cannot be confirmed."""
        ...

    async def resize(self, width: int, height: int) -> None: ...


@runtime_checkable
class JoinedScreen(Protocol):
    """An attachment that can read the screen with terminal soft wraps joined."""

    async def read_joined(self) -> bytes:
        """Return the visible UTF-8 text with LF for hard line breaks and spaces preserved."""
        ...


@runtime_checkable
class SecretPlace(Protocol):
    """A place that can hand secrets to the launched process alone."""

    @property
    def credential_scope(self) -> Literal["local", "remote"]:
        """Where the secrets go, so the kernel can apply its remote transfer setting."""
        ...


@runtime_checkable
class LoginPlace(Protocol):
    """A separate host that knows whether it can receive a harness's own login."""

    @property
    def receives_login(self) -> bool: ...


@runtime_checkable
class PassiveListing(Protocol):
    async def list_known(self) -> tuple[PlaceState, list[TerminalInfo]]:
        """List known availability and terminals without opening a connection."""


@runtime_checkable
class WorktreePlace(Protocol):
    async def worktree_root(self) -> str:
        """The place's private root for Git worktrees, created if needed."""
        ...


@runtime_checkable
class Place(Protocol):
    """A place of work.

    `id` is lowercase letters, digits and dashes, starting with a letter; `name` is one
    line for people. Every method but `state` raises `PlaceUnreachableError` when the place
    cannot be reached, and none of them starts a stopped machine.
    """

    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    async def state(self) -> PlaceState: ...

    async def start(self, spec: TerminalSpec) -> TerminalInfo:
        """Start a terminal; `TerminalExistsError` when the name is taken, and
        `TerminalFolderMissingError` on a confirmed folder refusal before starting."""
        ...

    async def terminals(self) -> list[TerminalInfo]:
        """Every terminal of the place, by name."""
        ...

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        """Attach to a terminal for as long as the context lasts; `TerminalNotFoundError` on
        entering when there is none."""
        ...

    async def end(self, name: str) -> None:
        """End a terminal and its command; `TerminalNotFoundError` when there is none."""
        ...

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        """Run a short command to its end, or stop it after `time_limit` seconds."""
        ...

    async def prepare(
        self, launch: str, files: Mapping[str, bytes], executable: Collection[str] = ()
    ) -> str:
        """Write the files one launch needs into a private folder of the place for that
        launch, in place of its earlier ones, and return the folder's path.

        `files` maps paths relative to the folder to their content; the paths in
        `executable` can be run. Every file is the owner's alone, since one may hold a
        token. Nothing is written outside the folder.
        """
        ...

    async def discard(self, launch: str) -> None:
        """Remove a launch's folder; nothing happens when there is none, so a session can
        always call it."""
        ...

    async def read_file(self, path: str) -> bytes:
        """A file's content; `FileNotFoundError` when there is none."""
        ...

    def follow(self, path: str, *, from_start: bool = False) -> AsyncIterator[bytes]:
        """The lines appended to a file, each with its newline, as they come; with
        `from_start`, the lines already there first. Waits for a missing file. After
        the file is truncated or replaced, reads it from its new start."""
        ...


PLACES: Kind[Place] = Kind("places", Place, lambda place: place.id)

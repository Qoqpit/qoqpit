"""Use the agent's transcript to resolve terminal input whose reply was lost."""

from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Literal

from qoqpit.kernel.places import Place, PlaceError

FILE_BOUNDARY = """import os, sys
try:
    info = os.stat(sys.argv[1])
except FileNotFoundError:
    print("missing")
else:
    print(info.st_dev, info.st_ino, info.st_size)
"""


@dataclass(frozen=True)
class FileBoundary:
    path: str | None
    identity: tuple[int, int] | None = None
    size: int = 0

    def contains(self, position: "InputPosition | None") -> bool:
        return (
            position is not None
            and self.after_paste(position)
            and (self.identity is None or self.identity == position.identity)
        )

    def after_paste(self, position: "InputPosition | None") -> bool:
        return (
            position is not None
            and self.path in (None, position.path)
            and position.offset >= self.size
        )


@dataclass(frozen=True)
class InputPosition:
    path: str
    offset: int
    identity: tuple[int, int] | None = None


WaitingState = Literal["waiting", "starting", "accepted", "uncertain", "removing", "removed"]


@dataclass
class WaitingInput:
    """The harness's copy of one message Qoqpit sent to its terminal."""

    text: str
    changed: Callable[["WaitingInput"], Awaitable[None]] | None = None
    state: WaitingState = "waiting"
    boundary: FileBoundary | None = None
    ambiguous: bool = False
    recorded: bool = False

    async def begin_paste(self, boundary: FileBoundary | None) -> bool:
        if self.state in ("removing", "removed"):
            return False
        self.state, self.boundary = "starting", boundary
        if self.changed is not None:
            await self.changed(self)
        return True

    async def unconfirmed(self) -> None:
        self.state = "uncertain"
        if self.changed is not None:
            await self.changed(self)


async def file_boundary(place: Place, path: str | None, limit: float) -> FileBoundary | None:
    """A missing file is a confirmed empty source. None means it could not be checked."""
    if path is None:
        return FileBoundary(path)
    with suppress(PlaceError, OSError, ValueError):
        found = await place.run(["python3", "-I", "-c", FILE_BOUNDARY, path], limit)
        if found.exit_code == 0 and not found.timed_out:
            data = found.stdout.strip()
            if data == b"missing":
                return FileBoundary(path)
            device, inode, size = map(int, data.split())
            return FileBoundary(path, (device, inode), size)
    return None


class InputConfirmation:
    """The source of the events followed by a harness, and its latest input attempt."""

    def __init__(self) -> None:
        self.offsets: dict[str, int] = {}
        self.record: InputPosition | None = None
        self.witness: InputPosition | None = None
        self.boundary: FileBoundary | None = None
        self.attempt: WaitingInput | None = None
        self.text = ""

    def read(self, path: str, line: bytes) -> None:
        start = self.offsets.get(path, 0)
        self.record = InputPosition(path, start)
        self.offsets[path] = start + len(line.removesuffix(b"\n")) + 1

    async def begin(self, place: Place, path: str | None, text: str, limit: float) -> bool:
        boundary = await file_boundary(place, path, limit)
        return boundary is not None and self.mark(boundary, text)

    def mark(self, boundary: FileBoundary, text: str) -> bool:
        path = boundary.path
        if path is not None and boundary.size < self.offsets.get(path, 0):
            return False
        self.boundary, self.text, self.witness = boundary, text, None
        return True

    def finish(self) -> None:
        self.boundary = self.witness = None
        self.attempt = None

    async def start_paste(self, message: WaitingInput) -> bool:
        if not await message.begin_paste(self.boundary):
            return False
        self.attempt = message
        return True

    def observe(self, text: str) -> None:
        if (
            self.boundary is not None
            and text == self.text
            and self.boundary.after_paste(self.record)
        ):
            self.witness = self.record

    async def confirmed(self, place: Place, limit: float) -> bool:
        if self.attempt is not None and self.attempt.state == "removed":
            self.finish()
        if self.boundary is None:
            return True
        if self.attempt is not None and self.attempt.ambiguous and not self.attempt.recorded:
            return False
        if self.witness is None:
            return False
        path, start = self.witness.path, self.witness.offset
        now = await file_boundary(place, path, limit)
        identity = self.boundary.identity
        if (
            now is None
            or now.identity is None
            or now.size <= start
            or (identity is not None and identity != now.identity)
        ):
            return False
        self.finish()
        return True

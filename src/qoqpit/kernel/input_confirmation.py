"""Use the agent's transcript to resolve terminal input whose reply was lost."""

from contextlib import suppress
from dataclasses import dataclass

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
        self.record: tuple[str, int] | None = None
        self.witness: tuple[str, int] | None = None
        self.boundary: FileBoundary | None = None
        self.text = ""

    def read(self, path: str, line: bytes) -> None:
        start = self.offsets.get(path, 0)
        self.record = path, start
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

    def observe(self, text: str) -> None:
        if self.boundary is None or self.record is None or text != self.text:
            return
        path, start = self.record
        if self.boundary.path in (None, path) and start >= self.boundary.size:
            self.witness = self.record

    async def confirmed(self, place: Place, limit: float) -> bool:
        if self.boundary is None:
            return True
        if self.witness is None:
            return False
        path, start = self.witness
        now = await file_boundary(place, path, limit)
        identity = self.boundary.identity
        if now is None or now.identity is None or now.size <= start:
            return False
        if identity is not None and identity != now.identity:
            return False
        self.finish()
        return True

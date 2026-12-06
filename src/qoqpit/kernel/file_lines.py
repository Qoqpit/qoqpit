"""Complete lines with byte positions from a place's file follower."""

from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import aclosing
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class FileLine:
    data: bytes
    offset: int


@runtime_checkable
class PositionedFiles(Protocol):
    def follow_lines(self, path: str, *, from_start: bool = False) -> AsyncGenerator[FileLine]:
        """Like Place.follow, with the starting byte offset in the current file."""
        ...


class LineBuffer:
    """Keep the partial line between reads of a file."""

    def __init__(self) -> None:
        self.pending = b""

    def feed(self, offset: int, data: bytes) -> Iterator[FileLine]:
        offset -= len(self.pending)
        *lines, self.pending = (self.pending + data).split(b"\n")
        for line in lines:
            data = line + b"\n"
            yield FileLine(data, offset)
            offset += len(data)


async def line_bytes(lines: AsyncGenerator[FileLine]) -> AsyncIterator[bytes]:
    async with aclosing(lines):
        async for line in lines:
            yield line.data

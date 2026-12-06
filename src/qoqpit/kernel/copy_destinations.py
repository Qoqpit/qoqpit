"""The contract for destinations that keep Qoqpit data copies."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Protocol, runtime_checkable

from qoqpit.kernel.kinds import Kind

MAX_COPY_FILE_BYTES = 50_000_000


class CopyError(Exception):
    """The destination could not read or keep the copy."""


class CopyChangedError(CopyError):
    """The destination has changed since its last read."""


@dataclass(frozen=True)
class CopyHead:
    revision: str
    installation: str
    created: datetime | None = None


@dataclass(frozen=True)
class CopyFile:
    content: bytes
    executable: bool = False


@dataclass(frozen=True)
class CopySnapshot:
    installation: str
    files: Mapping[PurePosixPath, CopyFile]
    omitted: tuple[PurePosixPath, ...] = ()


BeforeKeep = Callable[[CopyHead], Awaitable[None]]


@runtime_checkable
class CopyDestination(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def address(self) -> str:
        """The configured address, or an empty string while disabled."""
        ...

    def check_address(self, address: str) -> None:
        """Reject an invalid address before it is kept, without contacting the destination."""
        ...

    async def latest(self, address: str) -> CopyHead | None:
        """Read the current revision, or None for a destination with no copy yet."""
        ...

    async def read(self, address: str, *, expected: CopyHead) -> CopySnapshot:
        """Return the copy that was observed at `expected`, or report that it changed."""
        ...

    async def keep(
        self,
        address: str,
        snapshot: CopySnapshot,
        *,
        expected: CopyHead | None,
        before_keep: BeforeKeep | None = None,
    ) -> CopyHead:
        """Announce new revisions before publication and publish only from `expected`."""
        ...


COPY_DESTINATIONS: Kind[CopyDestination] = Kind(
    "copy-destinations", CopyDestination, lambda implementation: implementation.id
)

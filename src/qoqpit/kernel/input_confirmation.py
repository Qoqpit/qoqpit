"""Use the agent's transcript to resolve terminal input whose reply was lost."""

from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Literal

import anyio

from qoqpit.kernel.places import Place, PlaceError

INPUT_RECOVERY = (
    "The message may have reached the terminal. Later messages wait for it. "
    "Check the conversation. If the message is missing, submit the full draft in the terminal. "
    "If you cleared it, copy the exact waiting text from the conversation into the terminal "
    "and press Enter. Ending the terminal clears the waiting messages."
)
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


class InputPhaseError(OSError):
    """The queue could not record the start of input. No keys were written."""


@dataclass(frozen=True)
class LocalResult:
    text: str
    waiting: bool


@dataclass
class WaitingInput:
    """One attempt to type the kernel's waiting message in the terminal."""

    text: str
    changed: Callable[["WaitingInput"], Awaitable[None]] | None = None
    state: WaitingState = "waiting"
    boundary: FileBoundary | None = None
    ambiguous: bool = False
    recorded: bool = False
    draft_blocked: bool = False
    local_result: LocalResult | None = None
    pasted_before: bool = False
    """An earlier copy of this text began typing, so a draft that shows it is that paste."""
    shown: str | None = None
    """What the input box showed instead of the paste when its receipt became uncertain."""
    from_agent: bool = False
    """Another session's agent wrote the message, which a harness may deliver in another way."""

    async def report_local(self, text: str, *, waiting: bool = False) -> None:
        result = LocalResult(text, waiting)
        if not self.available or result == self.local_result:
            return
        previous, self.local_result = self.local_result, result
        if self.changed is not None:
            try:
                await self.changed(self)
            except OSError:
                self.local_result = previous
                raise

    @property
    def available(self) -> bool:
        return self.state not in ("removing", "removed")

    async def report_draft(self) -> None:
        if self.draft_blocked or self.changed is None or not self.available:
            return
        self.draft_blocked = True
        try:
            await self.changed(self)
        except OSError as error:
            self.draft_blocked = False
            raise InputPhaseError(str(error)) from error

    async def begin_paste(self, boundary: FileBoundary | None) -> bool:
        if not self.available:
            return False
        blocked, self.draft_blocked = self.draft_blocked, False
        self.state, self.boundary = "starting", boundary
        if self.changed is not None:
            try:
                await self.changed(self)
            except OSError as error:
                self.state, self.boundary = "waiting", None
                self.draft_blocked = blocked
                raise InputPhaseError(str(error)) from error
        return self.available

    async def before_first_key(self, *, empty: bool | None) -> bool:
        """Only a fresh empty composer lets an already recorded attempt start typing."""
        if self.state != "starting" or self.recorded:
            return False
        if empty is True or self.changed is None:
            return True
        blocked, self.draft_blocked = self.draft_blocked, empty is False
        self.state = "waiting"
        try:
            with anyio.CancelScope(shield=True):
                await self.changed(self)
        except OSError as error:
            self.state, self.draft_blocked = "starting", blocked
            raise InputPhaseError(str(error)) from error
        self.boundary, self.ambiguous = None, False
        return False

    async def not_taken(self) -> None:
        """The program said it took none of this attempt, as one not signed in says of a
        message: the message waits again, to be typed anew once the program takes input."""
        if self.state not in ("starting", "accepted", "uncertain") or self.recorded:
            return
        self.state = "waiting"
        if self.changed is not None:
            with anyio.CancelScope(shield=True):
                await self.changed(self)
        self.boundary, self.ambiguous, self.shown = None, False, None

    async def unconfirmed(self, shown: str | None = None) -> None:
        self.state, self.shown = "uncertain", shown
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


async def terminal_snapshot(place: Place, terminal: str, limit: float) -> bytes:
    with suppress(PlaceError, OSError), anyio.move_on_after(limit):
        async with place.attach(terminal) as client:
            return await client.read()
    return b""


class InputConfirmation:
    """The source of the events followed by a harness, and its latest input attempt."""

    def __init__(self) -> None:
        self.offsets: dict[str, int] = {}
        self.record: InputPosition | None = None
        self.witness: InputPosition | None = None
        self.boundary: FileBoundary | None = None
        self.attempt: WaitingInput | None = None
        self.text = ""

    def read(self, path: str, line: bytes, *, offset: int | None = None) -> None:
        start = self.offsets.get(path, 0) if offset is None else offset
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

    async def afresh(self) -> None:
        """The program began a new conversation with an empty box: an attempt whose paste it
        showed otherwise is gone, and waits to be typed anew; no earlier attempt is awaited."""
        attempt = self.attempt
        self.finish()
        if attempt is not None and attempt.state == "uncertain":
            await attempt.not_taken()

    async def start_paste(self, message: WaitingInput) -> bool:
        try:
            started = await message.begin_paste(self.boundary)
        except InputPhaseError:
            self.finish()
            raise
        if not started:
            return False
        self.attempt = message
        return True

    def observe(self, text: str) -> None:
        """Witness the attempt's text arriving after its paste. Another text arriving there
        while the attempt's Enter is uncertain means the box was sent without it: it is no
        longer awaited, and the kernel shows it as not delivered."""
        if self.boundary is None or not self.boundary.after_paste(self.record):
            return
        if text == self.text:
            self.witness = self.record
        elif self.attempt is not None and self.attempt.state == "uncertain":
            self.finish()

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

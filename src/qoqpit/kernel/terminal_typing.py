"""Paste and submit one terminal message without answering a dialog or sending a draft."""

import logging
import math
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass, field

import anyio

from qoqpit.kernel.input_confirmation import InputPhaseError, WaitingInput
from qoqpit.kernel.places import Attachment, InputUncertainError, Place, PlaceError
from qoqpit.kernel.terminal_order import TerminalInputOrder

PASTE = b"\x1b[200~", b"\x1b[201~"
DRAFT_UNCONFIRMED = "Review or clear the unconfirmed draft in the terminal."
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
LOOK_AGAIN = 0.05
SHOWN = 80

log = logging.getLogger(__name__)


def typed_text(text: str) -> str:
    return CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def columns(text: str) -> int:
    """The terminal cells a row of text takes."""
    return sum(
        2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        for char in text
        if not unicodedata.combining(char)
    )


def wrapped_rows_match(
    draft: str, expected: str, *, padded: bool = False, room: int | None = None
) -> bool:
    """An agent that draws its input box itself shows each line of a draft as rows of its own:
    it breaks a long line at spaces, which it leaves out, or inside a word longer than the row,
    and starts every line of the text on a new row. A `padded` box may also end a row with
    spaces of its own. A box whose rows hold `room` columns puts its cursor on an empty row of
    its own after a last row that fills them."""
    drawn = draft.split("\n")
    full = (
        room is not None
        and len(drawn) > 1
        and columns(drawn[-2].rstrip(" ") if padded else drawn[-2]) == room
    )
    if full and drawn[-1] == "" and not expected.endswith("\n"):
        drawn.pop()
    rows = iter(drawn)
    for line in expected.split("\n"):
        rest = line.rstrip(" ") if padded else line
        while (row := next(rows, None)) is not None:
            shown = row.rstrip(" ") if padded else row
            if not rest.startswith(shown) or (rest and not shown):
                return False
            if not (rest := rest[len(shown) :]):
                break
            rest = rest.lstrip(" ")
        else:
            return False
    return next(rows, None) is None


def paste_keys(text: str, *, bracketed: bool = True) -> bytes:
    data = text.encode()
    return PASTE[0] + data + PASTE[1] if bracketed else data


class DraftUnconfirmedError(InputUncertainError):
    """The terminal did not show the expected draft after pasting."""

    def __init__(self, message: str = DRAFT_UNCONFIRMED, *, shown: str | None = None) -> None:
        super().__init__(message)
        self.shown = shown


def box_reason(draft: str | None) -> str:
    """What the person is told when the input box did not show the paste."""
    if draft is None:
        seen = "the terminal showed no input box"
    elif not draft:
        seen = "the input box stayed empty"
    else:
        line = " ".join(draft.split())
        cut = f"{line[:SHOWN]}…" if len(line) > SHOWN else line
        seen = f"the input box showed other text: \u201c{cut}\u201d"
    return f"After the paste {seen}. Check the terminal before removing this message."


@dataclass(frozen=True)
class TypingText:
    text: str
    pause: float
    bracketed: bool = True


@dataclass
class TerminalTyping:
    place: Place
    terminal: str
    read: Callable[[Attachment, str | None], Awaitable[str | None]]
    timeout: float
    input_order: TerminalInputOrder | None = None
    submitted: Callable[[WaitingInput], Awaitable[None]] | None = field(default=None, kw_only=True)
    _revision: int | None = field(default=None, init=False, repr=False, compare=False)

    @asynccontextmanager
    async def composer(self, expected: str | None) -> AsyncIterator[tuple[Attachment, str | None]]:
        """None is a dialog or unknown screen, and an empty string is an empty composer."""
        with anyio.fail_after(self.timeout) as read:
            async with self.place.attach(self.terminal) as client:
                draft = await self.read(client, expected)
                read.deadline = math.inf
                yield client, draft

    async def type(
        self,
        message: WaitingInput,
        typing: TypingText,
        prepare: Callable[[WaitingInput], Awaitable[bool]],
        *,
        defer: bool = False,
    ) -> bool | None:
        """Return None before any keys, False for a deferred Enter, or True after Enter."""
        try:
            async with self.composer(None) as (_, visible):
                draft = visible
        except (PlaceError, OSError):
            return None
        if draft and message.pasted_before:
            return await self._submit_earlier(message, typing, prepare, defer=defer)
        if draft != "":
            if draft:
                await message.report_draft()
            return None
        outcome = None
        with anyio.CancelScope(shield=True) as writing:
            if await prepare(message):
                outcome = await self._paste(message, typing, writing, defer=defer)
        return outcome

    async def _submit_earlier(
        self,
        message: WaitingInput,
        typing: TypingText,
        prepare: Callable[[WaitingInput], Awaitable[bool]],
        *,
        defer: bool,
    ) -> bool | None:
        """Submit an earlier copy's paste left in the box when the box shows exactly this text,
        so that the message is given once and no new paste joins the old one."""
        try:
            async with self.composer(typing.text) as (_, draft):
                own = draft == typing.text
        except (PlaceError, OSError):
            return None
        if not own:
            await message.report_draft()
            return None
        outcome = None
        with anyio.CancelScope(shield=True):
            if await prepare(message):
                if self.input_order is not None:
                    self._revision = self.input_order.revision
                outcome = await self.submit(message, typing.text, defer=defer)
        return outcome

    async def _paste(
        self, message: WaitingInput, typing: TypingText, writing: anyio.CancelScope, *, defer: bool
    ) -> bool | None:
        pasted = False
        outcome = None
        try:
            async with self.composer(None) as (writer, draft):
                empty = None if draft is None else draft == ""
                if not await message.before_first_key(empty=empty) or not empty:
                    return None
                keys = paste_keys(typing.text, bracketed=typing.bracketed)
                async with self.input_order.lock if self.input_order else nullcontext():
                    if self.input_order is not None:
                        self._revision = self.input_order.revision
                    await self._write(writer, keys, "paste")
                pasted = True
                writing.shield = False
                await anyio.sleep(typing.pause)
                # Read a fresh screen, then use the same writer for both parts of the input.
                outcome = await self.submit(message, typing.text, defer=defer, writer=writer)
        except InputUncertainError:
            if not pasted:
                await message.unconfirmed()
            raise
        except InputPhaseError:
            raise
        except (PlaceError, OSError):
            if not pasted:
                await message.before_first_key(empty=None)
        return outcome

    async def submit(
        self,
        message: WaitingInput,
        expected: str,
        *,
        defer: bool = False,
        writer: Attachment | None = None,
    ) -> bool:
        # A slow agent shows an empty box until it draws the paste: look again until the timeout.
        late = anyio.current_time() + (self.timeout if writer is not None else 0)
        try:
            while True:
                entered = await self._enter(message, expected, late, writer=writer, defer=defer)
                if entered is not None:
                    return entered
                await anyio.sleep(LOOK_AGAIN)
        except InputUncertainError as error:
            shown = error.shown if isinstance(error, DraftUnconfirmedError) else None
            await message.unconfirmed(shown)
            raise
        except (PlaceError, OSError) as error:
            if message.state == "accepted":
                return True
            if defer:
                return False
            await message.unconfirmed()
            raise DraftUnconfirmedError(DRAFT_UNCONFIRMED) from error

    async def _enter(
        self,
        message: WaitingInput,
        expected: str,
        late: float,
        *,
        writer: Attachment | None,
        defer: bool,
    ) -> bool | None:
        """True after Enter, False to leave the draft, or None to look again."""
        async with (
            self.composer(expected) as (client, draft),
            self.input_order.lock if self.input_order else nullcontext(),
        ):
            if not message.available:
                return False
            if self.input_order is not None and self.input_order.revision != self._revision:
                raise DraftUnconfirmedError(DRAFT_UNCONFIRMED)
            if defer and draft is None:
                return False
            if draft == "" and anyio.current_time() < late:
                return None
            # An input box shows no spaces after the last word, such as the one a command
            # picked from a list ends in.
            if not draft or draft.rstrip(" ") != expected.rstrip(" "):
                log.warning(
                    "terminal %s: the input box shows %r, not the %d characters and %d line "
                    "breaks typed",
                    self.terminal,
                    draft if draft is None else draft[:200],
                    len(expected),
                    expected.count("\n"),
                )
                raise DraftUnconfirmedError(shown=box_reason(draft))
            await self._write(writer if writer is not None else client, b"\r", "Enter")
            message.state = "accepted"
            if self.submitted is not None:
                await self.submitted(message)
        return True

    @staticmethod
    async def _write(client: Attachment, keys: bytes, action: str) -> None:
        try:
            await client.send(keys)
        except InputUncertainError:
            raise
        except (PlaceError, OSError) as error:
            raise InputUncertainError(f"tmux did not confirm the {action}") from error

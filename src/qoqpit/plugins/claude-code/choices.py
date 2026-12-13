"""Change a running Claude Code session's model and reasoning effort for that session only,
and its auto-compact window, as the Ona cockpit does. Typing `/model` or `/effort` with a value
saves it as the default of every new session, so the model and the effort are chosen in the
`/model` picker and kept with its `s` ("use this session only"); the window is set with
`/autocompact`, which Claude Code also keeps for the model in `settings.json` (`modelSettings`).
`/compact` compacts the conversation now, confirmed by the boundary it writes. Claude Code says
what it did in the transcript, the only confirmation taken. While the picker is driven, the
session's look at the screen takes it for no question (`Driving`)."""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any, Protocol

import anyio

from qoqpit.plugin_api import (
    DOWN,
    ENTER,
    ESCAPE,
    LEFT,
    RIGHT,
    UP,
    Attachment,
    Change,
    ChangeOutcome,
    Changes,
    HarnessHistory,
    Place,
    PlaceError,
    TerminalKeys,
    paste_keys,
)

EFFORTS = ("low", "medium", "high", "xhigh", "max")
COMPACT = ("auto", *(f"{size}00k" for size in range(1, 10)), "1m")
CHANGES = Changes(
    frozenset({"model", "effort", "compact", "compaction"}), EFFORTS, COMPACT, compact_kept=True
)
ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
ROW = re.compile(r"^\s*(?:[↑↓]\s*)?(\u276f)?\s*(?:[↑↓]\s*)?(\d+)\.\s+(.+?)(?:\s{2,}(.*)|$)")
MARKS = re.compile(r"\s*(?:\((?:recommended|current|default)\)|[✔✓])\s*$", re.IGNORECASE)
SESSION_ONLY = "s to use this session only"
FOOTERS = (SESSION_ONLY, "Enter to save", "set as default")
SLIDER = re.compile(r"effort.*←/→ to adjust", re.IGNORECASE)
SET = re.compile(
    r"Set model to `(.+?)` (for this session only|and saved as .*?)(?: with `(\w+)` effort)?$"
)
SWITCH = re.compile(r"^[\s│|]*\u276f\s*1\.\s+Yes, switch to")
WINDOW = re.compile(r"Auto-compact window .*?(?:set to|unchanged)")
SAID = re.compile(r"<local-command-stdout>(.*?)</local-command-stdout>", re.DOTALL)
FAILED = re.compile(r"<local-command-stderr>(.*?)</local-command-stderr>|^(Error\b.*)", re.DOTALL)
TIMEOUT, CONFIRM, TYPE_PAUSE, ESCAPE_PAUSE = 2.0, 10.0, 0.2, 0.6
COMPACTING, LOOK = 600.0, 1.0
"""Seconds a compaction may take, and between two readings of the transcript meanwhile."""


class Driving:
    """The spans in which the plugin itself drives the `/model` picker. A look at the screen
    keeps what it saw only when no span was open as it began and none opened while it read,
    so that it takes the picker for no question; once the span ends, a question is one."""

    def __init__(self) -> None:
        self.turns = 0
        """Each opening and closing of a span counted: odd while one is open."""

    def mark(self) -> int:
        return self.turns

    def free(self, mark: int) -> bool:
        return mark == self.turns and not mark % 2

    @contextmanager
    def span(self) -> Iterator[None]:
        self.turns += 1
        try:
            yield
        finally:
            self.turns += 1


class Session(Protocol):
    place: Place
    terminal: str
    transcript: str | None
    ended: bool
    history: HarnessHistory
    driving: Driving
    sending: anyio.Lock
    typing: anyio.Lock
    measure: Any

    async def _typable(self) -> bool: ...

    async def _composer(self, client: Attachment, expected: str | None) -> str | None: ...


async def change(session: Session, change: Change) -> ChangeOutcome:
    if change.kind == "compaction":
        return await compact(session)
    async with session.sending, session.typing:
        if (busy := await not_ready(session)) is not None:
            return ChangeOutcome("busy", busy)
        if (transcript := session.transcript) is None:
            return ChangeOutcome("failed", "Claude Code's transcript was not found.")
        keys = TerminalKeys(session.place, session.terminal, TIMEOUT)
        size = len(await read(session.place, transcript))
        if change.kind == "compact":
            await keys.press(paste_keys(f"/autocompact {change.value}", bracketed=False))
            await anyio.sleep(TYPE_PAUSE)
            await keys.press(ENTER)
            outcome = await confirmed(keys, transcript, size, change)
            session.measure.forget()
            return outcome
        with session.driving.span():
            return await drive(keys, transcript, size, change)


async def drive(keys: TerminalKeys, transcript: str, size: int, change: Change) -> ChangeOutcome:
    """Open the picker, make the change in it, and leave it closed: by Escape when the change
    was not made, and once it closes by itself when it was."""
    await keys.press(paste_keys("/model", bracketed=False))
    await anyio.sleep(TYPE_PAUSE)
    await keys.press(ENTER)
    done = False
    try:
        failure = await choose(keys, change)
        if failure is not None:
            return ChangeOutcome("failed", failure)
        outcome = await confirmed(keys, transcript, size, change)
        done = outcome.result == "applied"
        return outcome
    finally:
        if done:
            await keys.until(lambda screen: not picker_open(screen), TIMEOUT)
        for _ in range(0 if done else 3):
            if not picker_open(await keys.screen()):
                break
            await keys.press(ESCAPE)
            await anyio.sleep(ESCAPE_PAUSE)


async def compact(session: Session) -> ChangeOutcome:
    """Type `/compact`, then wait, the keys free for a stop, for the boundary it writes."""
    if (transcript := session.transcript) is None:
        return ChangeOutcome("refused", "There is no conversation to compact yet.")
    async with session.sending, session.typing:
        if (busy := await not_ready(session)) is not None:
            return ChangeOutcome("busy", busy)
        keys = TerminalKeys(session.place, session.terminal, TIMEOUT)
        size = len(await read(session.place, transcript))
        await keys.press(paste_keys("/compact", bracketed=False))
        await anyio.sleep(TYPE_PAUSE)
        await keys.press(ENTER)
    with anyio.move_on_after(COMPACTING):
        while not session.ended:
            for entry in entries((await read(session.place, transcript))[size:]):
                facts = entry.get("compactMetadata")
                if entry.get("subtype") == "compact_boundary" and isinstance(facts, dict):
                    before, after = facts.get("preTokens"), facts.get("postTokens")
                    return ChangeOutcome("applied", before=whole(before), after=whole(after))
                if (said := refusal(entry)) is not None:
                    return ChangeOutcome("refused", f"Claude Code said: {said}")
            await anyio.sleep(LOOK)
        return ChangeOutcome("failed", "Claude Code ended before it had compacted.")
    return ChangeOutcome("failed", "Claude Code did not finish compacting in 10 minutes.")


def entries(added: bytes) -> list[dict[str, Any]]:
    found = []
    for line in added.splitlines():
        with suppress(ValueError):
            if isinstance(entry := json.loads(line), dict) and not entry.get("isSidechain"):
                found.append(entry)
    return found


def refusal(entry: dict[str, Any]) -> str | None:
    """What Claude Code wrote of a command it could not do, from its stderr or an error."""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else entry.get("content")
    if isinstance(content, str) and (found := FAILED.search(content.strip())) is not None:
        return " ".join((found[1] or found[2]).split()) or None
    return None


def whole(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


async def not_ready(session: Session) -> str | None:
    if session.ended:
        return "Claude Code has ended."
    state = session.history.state
    # A turn that ended in a question takes a change too; `_typable` refuses a dialog.
    if state.activity != "idle" and state.waiting_for != "question":
        return "The agent is not idle."
    if not await session._typable():  # noqa: SLF001 - the session's own check for a question
        return "Claude Code shows a question or a picker."
    with anyio.fail_after(TIMEOUT):
        async with session.place.attach(session.terminal) as client:
            draft = await session._composer(client, None)  # noqa: SLF001 - its message box
    if draft is None:
        return "Claude Code shows a question or a picker."
    return "The message box holds text." if draft else None


async def choose(keys: TerminalKeys, change: Change) -> str | None:
    """Press the keys that choose the change in the open picker and keep it for this session;
    the reason when the picker does not offer it."""
    lines = await keys.until(shown, TIMEOUT * 2)
    if lines is None:
        return "Claude Code did not show its picker."
    if SESSION_ONLY not in screen_text(lines):
        return "Claude Code's picker did not offer this session only."
    rows = picker_rows(lines)
    at = next((index for index, (marked, _, _) in enumerate(rows) if marked), None)
    if change.kind == "model":
        model = change.model
        to = next(
            (
                index
                for index, (_, name, about) in enumerate(rows)
                if model is not None
                and (name.lower() == model.name.lower() or f"({model.id})" in about)
            ),
            None,
        )
        if at is None or to is None:
            return "Claude Code's picker does not show the model."
        await keys.press(*[DOWN if to > at else UP] * abs(to - at), b"s")
    else:
        efforts = list((change.model.efforts if change.model else ()) or EFFORTS)
        slider = await keys.until(lambda screen: any(map(SLIDER.search, lines_of(screen))), 1)
        if at is None or change.value not in efforts or not slider:
            return "Claude Code's picker does not offer that effort."
        await keys.press(*[LEFT] * len(efforts), *[RIGHT] * efforts.index(change.value), b"s")
    return None


async def confirmed(
    keys: TerminalKeys, transcript: str, size: int, change: Change
) -> ChangeOutcome:
    """What Claude Code said of the command past `size` bytes of its transcript; a "Switch
    model?" it asks first is answered yes, the choice having been made for this session."""
    answered = change.kind == "compact"
    with anyio.move_on_after(CONFIRM):
        while True:
            for said in sayings((await read(keys.place, transcript))[size:]):
                if change.kind == "compact" and WINDOW.search(said):
                    return ChangeOutcome("applied")
                if change.kind != "compact" and (found := SET.search(said)) is not None:
                    if found[2] != "for this session only":
                        return ChangeOutcome("failed", f"Claude Code said: {said}")
                    model = change.value if change.kind == "model" else None
                    return ChangeOutcome("applied", model=model, effort=found[3])
                if said.startswith("Kept model as"):
                    return ChangeOutcome("failed", f"Claude Code said: {said}")
            if not answered and switch_asked(lines_of(await keys.screen())):
                await keys.press(ENTER)
                answered = True
            await anyio.sleep(0.2)
    return ChangeOutcome("failed", "Claude Code did not confirm the change.")


def sayings(added: bytes) -> list[str]:
    found = []
    for line in added.splitlines():
        with suppress(ValueError, AttributeError):
            content = json.loads(line).get("message", {}).get("content")
            if isinstance(content, str):
                found += [" ".join(said.split()) for said in SAID.findall(content)]
    return found


def lines_of(screen: bytes) -> list[str]:
    return ANSI.sub(b"", screen).decode(errors="replace").replace("\r", "").split("\n")


def screen_text(lines: list[str]) -> str:
    return " ".join(" ".join(lines).split())


def clean(text: str) -> str:
    cleaned = " ".join(text.split())
    while (shorter := MARKS.sub("", cleaned)) != cleaned:
        cleaned = shorter
    return cleaned


def shown(screen: bytes) -> list[str] | None:
    """The screen's lines once the whole picker shows, down to its keys under the rows."""
    lines = lines_of(screen)
    text = screen_text(lines)
    return lines if picker_rows(lines) and any(key in text for key in FOOTERS) else None


def picker_rows(lines: list[str]) -> list[tuple[bool, str, str]]:
    """The picker's rows as (marked, name, description), a row named by family ("Opus" beside
    "Opus 5.5 · Best for…") named by its description."""
    titles = [at for at, line in enumerate(lines) if "Select model" in line]
    rows = []
    for line in lines[titles[-1] :] if titles else []:
        if (found := ROW.match(line)) is not None:
            name, about = clean(found[3]), found[4] or ""
            first = clean(about.split("·")[0])
            named = first if first.lower().startswith(f"{name.lower()} ") else name
            rows.append((bool(found[1]), named, about))
    return rows


def picker_open(screen: bytes) -> bool:
    lines = lines_of(screen)
    text = screen_text(lines)
    return "Select model" in text or any(key in text for key in FOOTERS) or switch_asked(lines)


def switch_asked(lines: list[str]) -> bool:
    asked = any("Change effort level?" in line or "Switch model?" in line for line in lines)
    return asked and any(map(SWITCH.match, lines))


async def read(place: Place, path: str) -> bytes:
    with suppress(FileNotFoundError, PlaceError):
        return await place.read_file(path)
    return b""

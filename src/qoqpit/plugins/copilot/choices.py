"""Change a running Copilot session's model and reasoning effort for that session only, as the
Ona cockpit does: the model with `/model --session <id>`, the effort in the `/model` picker on
the row of the model in use, found by typing its id into the picker's search. Copilot writes
each change to its event log as `session.model_change`; before the first message, while it
keeps no log yet, the line it shows ("Model changed from … to … (medium) for this session")
is the confirmation. A compaction is `/compact`, whose end the event log says
(`session.compaction_complete`)."""

import json
import re
from collections.abc import Callable
from contextlib import suppress
from typing import Protocol

import anyio

from qoqpit.plugin_api import (
    ENTER,
    ESCAPE,
    LEFT,
    RIGHT,
    Attachment,
    Change,
    ChangeOutcome,
    Changes,
    HarnessHistory,
    Model,
    Place,
    PlaceError,
    TerminalKeys,
    WaitingFor,
    paste_keys,
)

CHANGES = Changes(frozenset({"model", "effort", "compaction"}))
EFFORTS = {
    "none": "None",
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "xhigh": "Extra High",
    "max": "Max",
}
ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
ROW = re.compile(r"^\s*\u276f\s+(.+?)\s{2,}.*←\s*(.+?)\s*→")
SAID = re.compile(r"Model changed from .+? to (?:[^•]+ • )?(.+?) \(([\w ]+)\) for this session")
NAMED = {label.lower(): effort for effort, label in EFFORTS.items()}
TIMEOUT, CONFIRM, TYPE_PAUSE, ESCAPE_PAUSE = 2.0, 10.0, 0.3, 0.6


class Screen(Protocol):
    @property
    def draft(self) -> str | None: ...

    @property
    def working(self) -> bool: ...

    @property
    def waiting(self) -> WaitingFor | None: ...


class Log(Protocol):
    working: bool
    permissions: dict[str, tuple[str, str]]
    questions: set[str]
    used: int | None

    def expect(self) -> None: ...


class Session(Protocol):
    place: Place
    terminal: str
    ended: bool
    history: HarnessHistory
    log: Log

    async def look(self, terminal: Attachment, *, confirm_paste: bool = False) -> Screen: ...

    async def locate(self) -> str | None: ...


async def change(session: Session, change: Change) -> ChangeOutcome:
    if change.kind not in CHANGES.kinds:
        return ChangeOutcome("refused", "GitHub Copilot has no such setting.")
    if (busy := await not_ready(session)) is not None:
        return ChangeOutcome("busy", busy)
    log = await session.locate()
    if log is None:
        return ChangeOutcome("failed", "GitHub Copilot's event log was not found.")
    keys = TerminalKeys(session.place, session.terminal, TIMEOUT)
    if change.kind == "effort":
        if change.model is None:
            return ChangeOutcome("failed", "The model in use is not known.")
        return await set_effort(keys, session.place, log, change.model, change.value)
    return await set_model(keys, session.place, log, change)


async def compact(session: Session, _change: Change) -> ChangeOutcome:
    """Type `/compact`; its end is what the event log says next (`Log.finished`)."""
    if session.log.used is None:
        return ChangeOutcome("refused", "There is no conversation to compact yet.")
    if (busy := await not_ready(session)) is not None:
        return ChangeOutcome("busy", busy)
    keys = TerminalKeys(session.place, session.terminal, TIMEOUT)
    session.log.expect()
    await keys.press(paste_keys("/compact"))
    await anyio.sleep(TYPE_PAUSE)
    await keys.press(ENTER)
    return ChangeOutcome("applied")


async def set_model(keys: TerminalKeys, place: Place, log: str, change: Change) -> ChangeOutcome:
    size, before = len(await read(place, log)), said(await keys.screen())
    await keys.press(paste_keys(f"/model --session {change.value}"))
    await anyio.sleep(TYPE_PAUSE)
    await keys.press(ENTER)
    names = {change.value, change.model.name if change.model else change.value}
    found = await changed(keys, log, (size, before), lambda model, _: model in names)
    if found is None:
        return ChangeOutcome("failed", "GitHub Copilot did not confirm the model.")
    effort = found[1]
    # Why: Copilot starts a model at its own effort; the one in use goes on where it is offered.
    kept, model = change.effort, change.model
    if model is not None and kept is not None and kept in model.efforts and kept != effort:
        after = await set_effort(keys, place, log, model, kept)
        effort = after.effort if after.result == "applied" else effort
    return ChangeOutcome("applied", model=change.value, effort=effort)


async def not_ready(session: Session) -> str | None:
    if session.ended:
        return "GitHub Copilot has ended."
    log = session.log
    if session.history.state.activity != "idle" or log.working or log.permissions or log.questions:
        return "The agent is not idle."
    with anyio.fail_after(TIMEOUT):
        async with session.place.attach(session.terminal) as terminal:
            screen = await session.look(terminal)
    if screen.working:
        return "The agent is not idle."
    if screen.waiting is not None or screen.draft is None:
        return "GitHub Copilot shows a question or a picker."
    return "The message box holds text." if screen.draft else None


async def set_effort(
    keys: TerminalKeys, place: Place, log: str, model: Model, effort: str
) -> ChangeOutcome:
    """On the model's row of the picker ←/→ moves the effort and stops at either end, and
    Enter takes the row for this session; Escape first empties the search, then closes it."""
    size, before = len(await read(place, log)), said(await keys.screen())
    await keys.press(paste_keys("/model"))
    await anyio.sleep(TYPE_PAUSE)
    await keys.press(ENTER)
    try:
        if not await keys.until(picker, TIMEOUT * 2):
            return ChangeOutcome("failed", "GitHub Copilot did not show its picker.")
        await keys.press(paste_keys(model.id))
        row = await keys.until(marked_row, TIMEOUT * 2)
        if row is None or row[0].lower() != model.name.lower():
            return ChangeOutcome("failed", "GitHub Copilot's picker did not show the model.")
        wanted = EFFORTS.get(effort, effort).lower()
        await keys.press(*[LEFT] * len(EFFORTS))
        for _ in range(len(EFFORTS) + 1):
            row = await keys.until(marked_row, TIMEOUT)
            if row is not None and row[1].lower() == wanted:
                await keys.press(ENTER)
                break
            await keys.press(RIGHT)
        else:
            return ChangeOutcome("failed", f"GitHub Copilot's picker does not offer {effort}.")
        if await changed(keys, log, (size, before), lambda _, set_to: set_to == effort) is None:
            return ChangeOutcome("failed", "GitHub Copilot did not confirm the effort.")
        return ChangeOutcome("applied", effort=effort)
    finally:
        for _ in range(3):
            if not picker(await keys.screen()):
                break
            await keys.press(ESCAPE)
            await anyio.sleep(ESCAPE_PAUSE)


def lines_of(screen: bytes) -> list[str]:
    return ANSI.sub(b"", screen).decode(errors="replace").replace("\r", "").split("\n")


def picker(screen: bytes) -> bool:
    text = " ".join(" ".join(lines_of(screen)).split())
    return "enter to select" in text and "esc to cancel" in text


def marked_row(screen: bytes) -> tuple[str, str] | None:
    """The picker's marked row as (the model's name, the effort it shows); the search line
    under it is marked too, without an effort."""
    found = next((row for line in lines_of(screen) if (row := ROW.match(line))), None)
    return None if found is None else (found[1].replace("✓", "").strip(), found[2].strip())


def text(value: object) -> str | None:
    return value if isinstance(value, str) else None


async def read(place: Place, path: str) -> bytes:
    with suppress(FileNotFoundError, PlaceError):
        return await place.read_file(path)
    return b""


def said(screen: bytes) -> list[tuple[str, str]]:
    """The changes the screen says were made, as (the model's name, the effort)."""
    lines = (line.rstrip(" ┃│") for line in lines_of(screen))
    found = SAID.findall(" ".join(" ".join(lines).split()))
    return [(name, NAMED.get(effort.lower(), effort.lower())) for name, effort in found]


async def changed(
    keys: TerminalKeys,
    path: str,
    since: tuple[int, list[tuple[str, str]]],
    wanted: Callable[[str | None, str | None], bool],
) -> tuple[str | None, str | None] | None:
    """The model and effort of the newest change Copilot wrote past `since`'s size of its log,
    or else showed since its screen `since`, that `wanted` accepts, within the time a change
    takes."""
    size, before = since
    with anyio.move_on_after(CONFIRM):
        while True:
            shown = said(await keys.screen())
            new = len(shown) > len(before) or shown[-1:] != before[-1:]
            if new and shown and wanted(*shown[-1]):
                return shown[-1]
            for line in reversed((await read(keys.place, path))[size:].splitlines()):
                with suppress(ValueError, AttributeError):
                    entry = json.loads(line)
                    if entry.get("type") == "session.model_change":
                        data = entry.get("data") or {}
                        found = (text(data.get("newModel")), text(data.get("reasoningEffort")))
                        if wanted(*found):
                            return found
            await anyio.sleep(0.2)
    return None

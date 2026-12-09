"""Read Codex's terminal screen."""

import json
import re
import runpy
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unicodedata import combining, east_asian_width

from qoqpit.plugin_api import WaitingFor

if TYPE_CHECKING:
    from collections.abc import Callable

model_picker = cast(
    "Callable[[list[str]], bool]",
    runpy.run_path(str(Path(__file__).with_name("picker.py")))["model_picker"],
)

ASKING = re.compile(r"\benter\b\W{0,3}(?:to )?(?:confirm|continue)\b", re.IGNORECASE)
"""The footer of a question on Codex's screen: `Press enter to confirm or esc to cancel`,
`enter confirm · esc skip`, `enter continue · esc back`, `Press enter to continue`."""
PERMISSION = re.compile(r"\btrust|\bapprov|\ballow\b|would you like to run", re.IGNORECASE)
SIGN_IN = re.compile(r"\bSign in with (?:ChatGPT|Device Code)\b")
"""A choice of the question Codex asks at its start while it is not signed in."""
SIGNED_OUT = (
    "Sign in on {place}: choose Sign in with ChatGPT in Codex's terminal. "
    "Messages sent meanwhile wait until then."
)
BOX, RULE, FOOTER = "\u203a", "\u2500", 3
CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
POSITION = re.compile(rb"(\d+);(\d+)H")
WARNING = r"⚠ \d+ warnings? · f2 to view"
IDLE_HINTS = re.compile(
    rf"(?:← for agents(?: · \? for shortcuts)?|\? for shortcuts)(?: {WARNING})?"
)
LOADING = re.compile(r">_ OpenAI Codex \(v[\w.-]+\)")
TEXT_INDENT = "  "
LARGE_PASTE = 1000
COMPOSER_MARGIN = 3
HYPHEN_END = re.compile(r"\w-\Z")
WORD = re.compile(r"\w")


def lines_of(screen: bytes) -> list[str]:
    raw = screen.replace(b"\r", b"").split(b"\n")
    lines = [" ".join(CODES.sub(b" ", line).decode(errors="replace").split()) for line in raw]
    return [line for line in lines if line]


def question_on(lines: list[str]) -> WaitingFor | None:
    """What a question Codex shows on the screen waits for, if it shows one."""
    if model_picker(lines):
        return "question"
    if not any(ASKING.search(line) for line in lines[-2:]):
        return None
    if any(SIGN_IN.search(line) for line in lines[-20:]):
        return "login"
    return "permission" if any(PERMISSION.search(line) for line in lines[-20:]) else "question"


def box_on(lines: list[str], *, entering: bool) -> bool:
    """Recognize the framed composer near the foot of the current screen."""
    match framed_contents(lines):
        case [prompt, *continued]:
            return prompt.startswith(BOX + " ") or (entering and prompt == BOX and bool(continued))
    return False


def loading(lines: list[str]) -> bool:
    """Codex draws an empty box under its banner, with neither its status nor `← for agents`
    below it, before its session is configured; a question may follow."""
    match lines:
        case [header, *_, prompt, _, "? for shortcuts"] if LOADING.fullmatch(header):
            return framed_contents(lines) == [prompt] == [BOX + " Ask Codex to do anything"]
    return False


def framed_contents(lines: list[str]) -> list[str]:
    match [index for index, line in enumerate(lines) if set(line) == {RULE}][-2:]:
        case [above, below] if below >= len(lines) - FOOTER - 1 or status(lines[below + 1 : -1]):
            return lines[above + 1 : below]
    return []


def status(rows: list[str]) -> bool:
    """Codex's status line, which names the model, the folder and the conversation's title,
    wraps over as many rows as a narrow terminal needs."""
    return bool(rows) and " · " in " ".join(rows)


def draft_start(rows: list[str]) -> int:
    """Continuation rows are indented under the prompt marker."""
    index = len(rows) - 1
    while index >= 0 and (not rows[index] or rows[index].startswith(TEXT_INDENT)):
        index -= 1
    return index


def unframed_box_on(screen: bytes, *, entering: bool) -> bool:
    return unframed_contents(screen, entering=entering) is not None


def unframed_contents(screen: bytes, *, entering: bool) -> list[str] | None:
    """Match the composer at the cursor with its status and hints below it."""
    content, _, position = screen.rpartition(b"\x1b[")
    if (cursor := POSITION.fullmatch(position)) is None:
        return None
    row, column = (int(cell) - 1 for cell in cursor.groups())
    rows = CODES.sub(b"", content).replace(b"\r", b"").decode(errors="replace").split("\n")
    match [line.rstrip() for line in rows]:
        case [*above, footer] if "" in above:
            gap = len(above) - 1 - above[::-1].index("")
            body, below = above[:gap], above[gap + 1 :]
            if not (all(line.startswith(TEXT_INDENT) for line in below) and status(below)):
                return None
            start = unframed_prompt(body, row, column, " ".join(footer.split()), entering=entering)
            if start is not None:
                return rows[start : len(body)]
    return None


def unframed_prompt(
    body: list[str], row: int, column: int, footer: str, *, entering: bool
) -> int | None:
    if entering:
        # Codex hides the shortcuts while it has a draft, leaving at most the warning.
        start = draft_start(body)
        hints_match = not footer or re.fullmatch(WARNING, footer) is not None
    else:
        start = len(body) - 1
        hints_match = IDLE_HINTS.fullmatch(footer) is not None
    if not (hints_match and 0 <= start <= row < len(body) and column >= len(TEXT_INDENT)):
        return None
    if body[start].startswith(BOX + " ") or (
        entering and body[start] == BOX and any(body[start + 1 :])
    ):
        return start
    return None


def read_composer(screen: bytes, keys: bytes) -> tuple[list[str], bool]:
    lines = lines_of(screen)
    entering = keys == b"\r"
    has_composer = (
        question_on(lines) is None
        and not loading(lines)
        and (box_on(lines, entering=entering) or unframed_box_on(screen, entering=entering))
    )
    return lines, has_composer


def box_empty(screen: bytes, lines: list[str]) -> bool | None:
    if question_on(lines) is not None or loading(lines):
        return None
    rows = framed_contents(lines)
    if rows == [BOX] or unframed_box_on(screen, entering=False):
        return True
    if rows == [BOX + " Ask Codex to do anything"] and b"\x1b[2mAsk Codex to do anything" in screen:
        return True
    if box_on(lines, entering=True) or unframed_box_on(screen, entering=True):
        return False
    return None


def composer_text(screen: bytes, lines: list[str], expected: str | None) -> str | None:
    empty = box_empty(screen, lines)
    if empty is None:
        return None
    if empty:
        return ""
    rows = CODES.sub(b"", screen).replace(b"\r", b"").decode(errors="replace").splitlines()
    borders = [at for at, row in enumerate(rows) if set(row.strip()) == {RULE}]
    if framed_contents(lines):
        top, bottom = borders[-2:]
        draft = rows[top + 1 : bottom]
    else:
        draft = unframed_contents(screen, entering=True) or []
    if not draft:
        return None
    first, *continued = draft
    text = "\n".join(
        [
            first.removeprefix(BOX).removeprefix(" "),
            *(row.removeprefix(TEXT_INDENT) for row in continued),
        ]
    )
    if (
        expected is not None
        and len(expected) > LARGE_PASTE
        and text == f"[Pasted Content {len(expected)} chars]"
    ):
        return expected
    return text


def columns(text: str) -> int:
    return sum(
        2 if east_asian_width(char) in ("W", "F") else 1 for char in text if not combining(char)
    )


def matches_wrapped(draft: str, expected: str, width: int) -> bool:
    """Codex redraws visual wraps as separate rows rather than letting the terminal wrap."""
    room = width - COMPOSER_MARGIN
    if room < 1:
        return False
    *rows, last = draft.split("\n")
    for row in rows:
        if not expected.startswith(row):
            return False
        rest = after_row(row, expected[len(row) :], room)
        if rest is None:
            return False
        expected = rest
    return expected == last


def after_row(row: str, rest: str, room: int) -> str | None:
    """The text after a row Codex ended: a new line of the text; or, where the rest of the line
    did not fit, a break at spaces, which it leaves out, or after a hyphen inside a word. Codex
    balances the rows of a paragraph, so a break may come before a word that would fit."""
    if rest.startswith("\n"):
        return rest[1:]
    tail = rest.lstrip(" ")
    if columns(row) == room:
        return tail
    if not row or columns(row) + columns(rest.partition("\n")[0]) <= room:
        return None
    if tail != rest:
        return tail if tail and not tail.startswith("\n") else None
    return rest if HYPHEN_END.search(row) and WORD.match(rest) else None


def toml_string(text: str) -> str:
    """`text` as a TOML string, which `-c key=value` takes as it is."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")

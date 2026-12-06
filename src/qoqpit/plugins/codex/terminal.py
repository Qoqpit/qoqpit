"""Read Codex's terminal screen and build the keys that type a message."""

import json
import re

from qoqpit.plugin_api import Place, WaitingFor, WaitingInput, terminal_snapshot

ASKING = re.compile(r"\benter\b\W{0,3}(?:to )?(?:confirm|continue)\b", re.IGNORECASE)
"""The footer of a question on Codex's screen: `Press enter to confirm or esc to cancel`,
`enter confirm · esc skip`, `enter continue · esc back`, `Press enter to continue`."""
PERMISSION = re.compile(r"\btrust|\bapprov|\ballow\b|would you like to run", re.IGNORECASE)
BOX, RULE, FOOTER = "\u203a", "\u2500", 3
CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
POSITION = re.compile(rb"(\d+);(\d+)H")
WARNING = r"⚠ \d+ warnings? · f2 to view"
IDLE_HINTS = re.compile(rf"(?:← for agents · )?\? for shortcuts(?: {WARNING})?")
TEXT_INDENT = "  "
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
PASTE = b"\x1b[200~", b"\x1b[201~"


def lines_of(screen: bytes) -> list[str]:
    raw = screen.replace(b"\r", b"").split(b"\n")
    lines = [" ".join(CODES.sub(b" ", line).decode(errors="replace").split()) for line in raw]
    return [line for line in lines if line]


def question_on(lines: list[str]) -> WaitingFor | None:
    """What a question Codex shows on the screen waits for, if it shows one."""
    if not any(ASKING.search(line) for line in lines[-2:]):
        return None
    return "permission" if any(PERMISSION.search(line) for line in lines[-20:]) else "question"


def box_on(lines: list[str], *, entering: bool) -> bool:
    """Recognize the framed composer near the foot of the current screen."""
    match framed_contents(lines):
        case [prompt, *continued]:
            return prompt.startswith(BOX + " ") or (entering and prompt == BOX and bool(continued))
    return False


def framed_contents(lines: list[str]) -> list[str]:
    match [index for index, line in enumerate(lines) if set(line) == {RULE}][-2:]:
        case [above, below] if below >= len(lines) - FOOTER - 1:
            return lines[above + 1 : below]
    return []


def draft_start(rows: list[str]) -> int:
    """Continuation rows are indented under the prompt marker."""
    index = len(rows) - 1
    while index >= 0 and (not rows[index] or rows[index].startswith(TEXT_INDENT)):
        index -= 1
    return index


def unframed_box_on(screen: bytes, *, entering: bool) -> bool:
    """Match the composer at the cursor with its status and hints below it."""
    content, _, position = screen.rpartition(b"\x1b[")
    if (cursor := POSITION.fullmatch(position)) is None:
        return False
    row, column = (int(cell) - 1 for cell in cursor.groups())
    rows = CODES.sub(b"", content).decode(errors="replace").split("\n")
    match [line.rstrip() for line in rows]:
        case [*body, "", status, footer] if status.startswith(TEXT_INDENT) and " · " in status:
            return unframed_prompt(body, row, column, " ".join(footer.split()), entering=entering)
    return False


def unframed_prompt(body: list[str], row: int, column: int, footer: str, *, entering: bool) -> bool:
    if entering:
        # Codex hides the shortcuts while it has a draft, leaving at most the warning.
        start = draft_start(body)
        hints_match = not footer or re.fullmatch(WARNING, footer) is not None
    else:
        start = len(body) - 1
        hints_match = IDLE_HINTS.fullmatch(footer) is not None
    if not (hints_match and 0 <= start <= row < len(body) and column >= len(TEXT_INDENT)):
        return False
    return body[start].startswith(BOX + " ") or (
        entering and body[start] == BOX and any(body[start + 1 :])
    )


def read_composer(screen: bytes, keys: bytes) -> tuple[list[str], bool]:
    lines = lines_of(screen)
    entering = keys == b"\r"
    has_composer = question_on(lines) is None and (
        box_on(lines, entering=entering) or unframed_box_on(screen, entering=entering)
    )
    return lines, has_composer


def box_empty(screen: bytes, lines: list[str]) -> bool | None:
    if question_on(lines) is not None:
        return None
    rows = framed_contents(lines)
    if rows == [BOX] or unframed_box_on(screen, entering=False):
        return True
    if rows == [BOX + " Ask Codex to do anything"] and b"\x1b[2mAsk Codex to do anything" in screen:
        return True
    if box_on(lines, entering=True) or unframed_box_on(screen, entering=True):
        return False
    return None


async def guard_box(screen: bytes, lines: list[str], message: WaitingInput) -> bool:
    empty = box_empty(screen, lines)
    if empty is False:
        await message.report_draft()
    return empty is True


async def can_type(place: Place, terminal: str, limit: float, message: WaitingInput) -> bool:
    screen = await terminal_snapshot(place, terminal, limit)
    return await message.before_first_key(empty=box_empty(screen, lines_of(screen)))


def typed_text(text: str) -> str:
    return CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def pasted(text: str) -> bytes:
    return PASTE[0] + typed_text(text).encode() + PASTE[1]


def toml_string(text: str) -> str:
    """`text` as a TOML string, which `-c key=value` takes as it is."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")

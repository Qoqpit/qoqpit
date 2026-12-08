"""Recognize Copilot's native composer and dialogs in a terminal snapshot."""

import re
from typing import NamedTuple

from qoqpit.plugin_api import WaitingFor, columns

ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
PROMPT = "\u276f"
START_PERMISSION = "confirm folder trust"
SIGN_IN = re.compile(r"(?:please |must |to use copilot, )(?:run )?(?:/login|sign in|log in)")
CURSOR = re.compile(rb"\x1b\[\d+;(\d+)H((?:\x1b\[\??[0-9;]*[A-Za-z]|\x1b=)*)\Z")
MODE = re.compile(r"^(?:← open sidebar · )?(?:interactive|plan|autopilot)(?: · |…)")


class Screen(NamedTuple):
    draft: str | None = None
    working: bool = False
    waiting: WaitingFor | None = None
    tool_permission: bool = False


def typed_draft(draft: str, plain: bytes) -> str:
    """The draft in a joined screen without the spaces Copilot writes past the end of its last
    row over what a longer, earlier draft left there: it keeps the cursor right after the text,
    as the `plain` screen's end says."""
    cursor = CURSOR.search(plain)
    if cursor is None or b"\x1b[?25l" in cursor[2]:
        return draft
    end = int(cursor[1]) - len(f"{PROMPT} ") - 1
    while draft.endswith(" ") and columns(draft.rpartition("\n")[2]) > end:
        draft = draft[:-1]
    return draft


def screen_of(raw: bytes, *, joined: bool = False) -> Screen:
    try:
        text = ANSI.sub(b"", raw).decode(errors="strict" if joined else "replace")
    except UnicodeDecodeError:
        text = ""
    lines = text.split("\n") if joined else [line.rstrip(" ") for line in text.splitlines()]
    while lines and not lines[-1].strip(" "):
        lines.pop()
    rules = [at for at, line in enumerate(lines) if line.startswith("────")]
    match rules[-2:]:
        case [top, bottom] if bottom == len(lines) - 2 and bottom > top + 1:
            footer = lines[-1].strip().lower()
            if lines[top + 1].startswith(PROMPT):
                draft = "\n".join(
                    [
                        lines[top + 1].removeprefix(PROMPT).removeprefix(" "),
                        *(line.removeprefix("  ") for line in lines[top + 2 : bottom]),
                    ]
                )
                if "ctrl+c" in footer and "interrupt" in footer:
                    return Screen(draft, working=True)
                if MODE.match(footer):
                    if any(SIGN_IN.search(line.lower()) for line in lines[max(0, top - 8) : top]):
                        return Screen(waiting="question")
                    return Screen(draft)
    tail = "\n".join(lines[-24:]).lower()
    if "esc to cancel" in tail and lines[-1].lstrip().startswith("╰"):
        if START_PERMISSION in tail:
            return Screen(waiting="permission")
        is_permission = "awaiting approval" in tail or "esc to stop" in tail
        return Screen(
            waiting="permission" if is_permission else "question", tool_permission=is_permission
        )
    return Screen(waiting="question") if SIGN_IN.search(tail) else Screen()

"""Recognize Copilot's native composer and dialogs in a terminal snapshot."""

import re
from typing import NamedTuple

from qoqpit.plugin_api import WaitingFor

ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
PROMPT = "\u276f"
START_PERMISSION = "confirm folder trust"
SIGN_IN = re.compile(r"(?:please |must |to use copilot, )(?:run )?(?:/login|sign in|log in)")
MODE = re.compile(r"^(?:← open sidebar · )?(?:interactive|plan|autopilot)(?: · |…)")


class Screen(NamedTuple):
    draft: str | None = None
    working: bool = False
    waiting: WaitingFor | None = None
    tool_permission: bool = False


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

"""Recognize Copilot's native composer and dialogs in a terminal snapshot."""

import re
from typing import NamedTuple

from qoqpit.plugin_api import WaitingFor, columns

ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
PROMPT = "\u276f"
START_PERMISSION = "confirm folder trust"
SIGN_IN = re.compile(
    r"(?:please |must |to use copilot, )(?:run |use )?(?:/login|sign in|log in)|must be logged in"
)
"""What Copilot says while it is not signed in: `Please use /login to sign in to use Copilot`,
and of a message it took none of, `✗ You must be logged in to send messages. Please run
/login`, as Copilot 1.0.124 says them."""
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
                        return Screen(waiting="login")
                    return Screen(draft)
    tail = "\n".join(lines[-24:]).lower()
    if "esc to cancel" in tail and lines[-1].lstrip().startswith("╰"):
        if START_PERMISSION in tail:
            return Screen(waiting="permission")
        is_permission = "awaiting approval" in tail or "esc to stop" in tail
        return Screen(
            waiting="permission" if is_permission else "question", tool_permission=is_permission
        )
    return Screen(waiting="login") if SIGN_IN.search(tail) else Screen()


def box_rows(height: int) -> int:
    """The rows Copilot's input box shows at most, as its 1.0.118 package sets them; a taller
    draft shows its last rows, with no sign that others are hidden."""
    return max(3, (height - 4) // 2)


def shows_end(draft: str, expected: str, room: int, height: int) -> bool:
    """A box at its full `height`, of rows that hold `room` columns, shows the end of
    `expected` drawn as Copilot draws it, from inside its text: each row is the end of what is
    left of its line once the space the break leaves out is gone, and some of the text is left
    above the first row."""
    rows = [row.rstrip(" ") for row in draft.split("\n")]
    if len(rows) != height:
        return False
    full = len(rows) > 1 and columns(rows[-2]) == room
    if full and rows[-1] == "" and not expected.endswith("\n"):
        rows.pop()
    if any(columns(row) > room for row in rows):
        return False
    lines = expected.split("\n")
    rest = lines.pop().rstrip(" ")
    for at in range(len(rows) - 1, -1, -1):
        row = rows[at]
        if (row and not rest.endswith(row)) or (rest and not row):
            return False
        rest = rest[: len(rest) - len(row)].rstrip(" ")
        if at == 0:
            return bool(rest or lines)
        if not rest:
            if not lines:
                return False
            rest = lines.pop().rstrip(" ")
    return False


def same_end(draft: str, expected: str) -> bool:
    """The draft's last row ends with as many spaces as the text it should show."""
    last, line = draft.rpartition("\n")[2], expected.rpartition("\n")[2]
    return len(last) - len(last.rstrip(" ")) == len(line) - len(line.rstrip(" "))


SIGNED_OUT = (
    "Sign in on {place}: run /login in GitHub Copilot's terminal. "
    "Messages sent meanwhile wait until then."
)
ASKS = "GitHub Copilot asks: {title}. Allow or refuse it in its terminal."


def reason_of(
    waiting: WaitingFor | None,
    place: str,
    requests: dict[str, tuple[str, str]],
    titles: dict[str, tuple[str, str]],
) -> str | None:
    """What the person is told of a wait: where to sign in, or the oldest open request whose
    box Copilot draws for them, by its title in `titles` (its log's `intention`), which holds
    only the requests Qoqpit leaves to them."""
    if waiting == "login":
        return SIGNED_OUT.format(place=place)
    asked = [title for id in requests if (title := titles.get(id, ("", ""))[0].strip())]
    if waiting == "permission" and asked:
        return ASKS.format(title=asked[0].rstrip("."))
    return None

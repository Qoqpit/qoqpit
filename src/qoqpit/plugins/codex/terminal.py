"""Read Codex's terminal screen and build the keys that type a message."""

import json
import re

from qoqpit.plugin_api import WaitingFor

ASKING = re.compile(r"\benter\b\W{0,3}(?:to )?(?:confirm|continue)\b", re.IGNORECASE)
"""The footer of a question on Codex's screen: `Press enter to confirm or esc to cancel`,
`enter confirm · esc skip`, `enter continue · esc back`, `Press enter to continue`."""
PERMISSION = re.compile(r"\btrust|\bapprov|\ballow\b|would you like to run", re.IGNORECASE)
BOX, RULE, FOOTER = "\u203a", "\u2500", 3
CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")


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


def box_on(lines: list[str]) -> bool:
    """Recognize the framed composer near the foot of the current screen."""
    match [index for index, line in enumerate(lines) if set(line) == {RULE}][-2:]:
        case [above, below] if below >= len(lines) - FOOTER - 1 and question_on(lines) is None:
            return below > above + 1 and lines[above + 1].startswith(BOX + " ")
    return False


def typed_text(text: str) -> str:
    return CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def pasted(text: str) -> bytes:
    return PASTE[0] + typed_text(text).encode() + PASTE[1]


def toml_string(text: str) -> str:
    """`text` as a TOML string, which `-c key=value` takes as it is."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")

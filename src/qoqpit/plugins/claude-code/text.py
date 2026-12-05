"""Read Claude Code's text and build the terminal keys that give it a message."""

import json
import re
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from qoqpit.plugin_api import WaitingFor

MOVES = ("SessionStart", "Kept")
PASTED = re.compile(
    r'\n*<pasted_content id="([^"]*)">\n(.*?)\n</pasted_content id="\1">\n?', re.DOTALL
)
ESCAPED = re.compile(r"<\\(/?)pasted_content(?![\w-])")
FOOTERS = ("Enter to confirm", "Esc to cancel", "Esc to exit", "Esc to close")
"""What the last lines of the screen show while Claude Code asks a question."""
CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
PASTE = b"\x1b[200~", b"\x1b[201~"


def person_text(text: str) -> str:
    """What the person wrote, from the transcript, which wraps a long paste in tags and
    escapes the person's own text that looks like them."""
    text = PASTED.sub(lambda match: match[2], text)
    return ESCAPED.sub(r"<\1pasted_content", text).strip()


def question_on(screen: bytes) -> WaitingFor | None:
    """What a question Claude Code shows on the screen waits for, if it shows one."""
    raw = screen.replace(b"\r", b"").split(b"\n")
    lines = [" ".join(CODES.sub(b" ", line).decode(errors="replace").split()) for line in raw]
    lines = [line for line in lines if line]
    if not any(footer in line for line in lines[-3:] for footer in FOOTERS):
        return None
    return "permission" if any("trust" in line.lower() for line in lines[-15:]) else "question"


def message_keys(text: str) -> tuple[str, bytes]:
    text = CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    pasted = "\n" in text or "\t" in text
    keys = PASTE[0] + text.encode() + PASTE[1] if pasted else text.encode()
    return text, keys


def followed(record: bytes) -> bytes:
    """What a launch made again keeps of the earlier launch's record: the transcript it
    followed and when it last heard, and none of the state of a program that has ended."""
    kept: dict[str, Any] = {}
    for line in map(parse, record.split(b"\n")[:-1]):
        if isinstance(line.get("transcript"), str) and (line.get("event") in MOVES or not kept):
            kept = {key: line.get(key) for key in ("transcript", "conversation")}
        kept = kept and kept | {"event": "Kept", "at": line.get("at")}
    return json.dumps(kept).encode() + b"\n" if kept else b""


def parse(line: bytes) -> dict[str, Any]:
    with suppress(ValueError):
        return value if isinstance(value := json.loads(line), dict) else {}
    return {}


def moment(value: object) -> datetime:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, UTC)
    with suppress(ValueError, TypeError):
        return datetime.fromisoformat(str(value))
    return datetime.now(UTC)


def blocks(content: object) -> list[dict[str, Any]]:
    return [item for item in content if isinstance(item, dict)] if isinstance(content, list) else []


def texts(content: object) -> list[str]:
    return [item["text"] for item in blocks(content) if isinstance(item.get("text"), str)]

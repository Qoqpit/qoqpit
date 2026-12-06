"""Read Claude Code's text and build the terminal keys that give it a message."""

import json
import re
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

import anyio

from qoqpit.plugin_api import (
    Attachment,
    ConversationEvent,
    InputConfirmation,
    Place,
    WaitingFor,
    WaitingInput,
    terminal_snapshot,
)

MOVES = ("SessionStart", "Kept")
PASTED = re.compile(
    r'\n*<pasted_content id="([^"]*)">\n(.*?)\n</pasted_content id="\1">\n?', re.DOTALL
)
ESCAPED = re.compile(r"<\\(/?)pasted_content(?![\w-])")
NOISE = re.compile(
    r"<(system-reminder|task-notification|agent-message|cross-session-message|"
    r"(?:local-)?command-[\w-]+|bash-[\w-]+)(?=[\s/>])(?:[^>]*?/>|[^>]*>.*?</\1>)",
    re.DOTALL,
)
NOTICE_BY_ORIGIN = {
    "scheduled": "Scheduled prompt.",
    "task_notification": "Background task notification.",
    "peer": "Message from another session.",
}
INTERRUPTED = "[Request interrupted by user"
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


def box_empty(screen: bytes) -> bool | None:
    if question_on(screen):
        return None
    rows = [line.strip() for line in CODES.sub(b"", screen).decode(errors="replace").splitlines()]
    borders = [at for at, row in enumerate(rows) if set(row) == {"─"}]
    match borders[-2:]:
        case [top, bottom] if bottom > top + 1 and not any(rows[bottom + 5 :]):
            prompt = rows[top + 1 : bottom]
            if prompt[0].startswith("\u276f"):
                return prompt[0] == "\u276f" and not any(prompt[1:])
    return None


async def guard_box(client: Attachment, message: WaitingInput | None, limit: float) -> bool:
    if message is None or message.changed is None:
        return True
    with anyio.move_on_after(limit):
        empty = box_empty(await client.read())
        if empty is False:
            await message.report_draft()
        return empty is True
    return False


async def start_message(
    receipt: InputConfirmation, place: Place, terminal: str, limit: float, message: WaitingInput
) -> bool:
    if not await receipt.start_paste(message):
        return False
    if message.changed is None:
        return True
    screen = await terminal_snapshot(place, terminal, limit)
    return await message.before_first_key(empty=box_empty(screen))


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


def origin_kind(entry: dict[str, Any]) -> str | None:
    origin = entry.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    return kind if isinstance(kind, str) else None


def user_notice(entry: dict[str, Any]) -> str | None:
    if entry.get("isCompactSummary"):
        return "Claude Code compacted the conversation."
    for origin in (entry.get("turnOrigin"), origin_kind(entry)):
        if isinstance(origin, str) and origin != "human":
            return NOTICE_BY_ORIGIN.get(origin, "Claude Code started a turn.")
    return None


def queued_prompt(attachment: object) -> tuple[list[str], str | None]:
    if (
        not isinstance(attachment, dict)
        or attachment.get("type") != "queued_command"
        or attachment.get("commandMode", "prompt") != "prompt"
    ):
        return [], None
    origin = origin_kind(attachment)
    if origin != "human":
        return [], NOTICE_BY_ORIGIN.get(origin or "", "Claude Code queued an input.")
    prompt = attachment.get("prompt")
    return [prompt] if isinstance(prompt, str) else [], None


def prompt_text(words: list[str]) -> str:
    kept = []
    for word in words:
        visible = NOISE.sub("", word)
        if visible.strip() or visible == word:
            kept.append(visible)
    return person_text("\n".join(kept))


def user_content(content: object) -> tuple[list[dict[str, Any]], list[str], bool]:
    if isinstance(content, str):
        return [], [content], False
    parts = blocks(content)
    words = texts([part for part in parts if part.get("type") == "text"])
    interrupted = len(parts) == len(words) == 1 and words[0].startswith(INTERRUPTED)
    return parts, words, interrupted


def tool_results(
    uuid: str, parts: list[dict[str, Any]], at: datetime
) -> Iterator[ConversationEvent]:
    for index, part in enumerate(parts):
        if part.get("type") == "tool_result":
            result = part.get("content")
            text = result if isinstance(result, str) else "\n".join(texts(result))
            call, error = part.get("tool_use_id"), part.get("is_error") is True
            yield ConversationEvent(
                f"{uuid}:{index}", "tool-result", at, text, call=call, error=error
            )

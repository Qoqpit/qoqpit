"""Read the fields a Codex rollout writes for the conversation, its tools and its context.

How full the conversation is comes from each `token_count`, as the Ona cockpit reads it: the
last request's input and the window Codex names with it; the count that follows a compaction
has no request, only what the compaction left, as its total. Codex compacts by itself at nine
tenths of the window, or at a lower `model_auto_compact_token_limit` it was started with.
"""

import json
import re
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio

from qoqpit.plugin_api import (
    Change,
    ChangeOutcome,
    Context,
    ConversationEvent,
    EventImage,
    FileBoundary,
    HarnessError,
    InputPosition,
    Place,
    Usage,
    addressed_image,
)

FIND = Path(__file__).with_name("find.py").read_text()
TOOLS = {"function_call": "arguments", "custom_tool_call": "input", "local_shell_call": "action"}
OWN_LIMIT = re.compile(r"model_auto_compact_token_limit=(\d+)")
COMPACTING, LOOK, COUNTED = 600.0, 0.5, 10.0
"""Seconds a compaction may take, between two looks for its end, and that Codex is given to
count what a compaction left."""


async def check_followable(place: Place) -> None:
    """Refuse a place where the rollout cannot be found: `find.py` needs Python 3 on Linux
    with readable /proc file descriptors, or on macOS."""
    supported = False
    with suppress(FileNotFoundError):
        probe = await place.run(["python3", "-I", "-c", FIND], 10)
        supported = probe.exit_code == 0 and not probe.timed_out
    if not supported:
        raise HarnessError(
            f"Codex cannot be followed in {place.name}: "
            "its transcript needs Python 3 on macOS, "
            "or on Linux with readable /proc file descriptors"
        )


async def input_source(
    place: Place, pid: int | None, resume: str | None, limit: float
) -> tuple[FileBoundary, bool, int] | None:
    if pid is None:
        return None
    args = [str(pid), "--input-source", *([resume] if resume is not None else [])]
    found = await place.run(["python3", "-I", "-c", FIND, *args], limit)
    if found.exit_code == 0 and not found.timed_out:
        with suppress(ValueError, TypeError):
            source = json.loads(found.stdout)
            if source is None:
                return FileBoundary(None), False, 0
            path, device, inode, size, opened, earlier = source
            return FileBoundary(path, (device, inode), size), bool(opened), int(earlier)
    return None


def parse(line: bytes) -> dict[str, Any]:
    with suppress(ValueError):
        return value if isinstance(value := json.loads(line), dict) else {}
    return {}


def moment(value: object) -> datetime:
    with suppress(ValueError, TypeError):
        return datetime.fromisoformat(str(value))
    return datetime.now(UTC)


def words(content: object) -> str:
    parts = content if isinstance(content, list) else []
    texts = [p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)]
    return "\n".join(texts)


def tool_input(kind: str, payload: dict[str, Any]) -> str:
    value = payload.get(TOOLS[kind])
    if isinstance(value, str):
        with suppress(ValueError):
            json.loads(value)
            return value
        return json.dumps({"input": value}, ensure_ascii=False)
    return json.dumps(value if isinstance(value, dict) else {}, ensure_ascii=False)


def tool_call(id: str, kind: str, payload: dict[str, Any], at: datetime) -> ConversationEvent:
    tool = payload.get("name") if isinstance(payload.get("name"), str) else "shell"
    call = payload.get("call_id") if isinstance(payload.get("call_id"), str) else None
    text = tool_input(kind, payload)
    return ConversationEvent(id, "tool-call", at, text, None, tool, call)


def output_of(output: object) -> str:
    output = output.get("content") if isinstance(output, dict) else output
    return output if isinstance(output, str) else words(output)


def images_of(content: object) -> tuple[EventImage, ...]:
    """The pictures of a message's or a tool output's parts, each a `data:` address."""
    content = content.get("content") if isinstance(content, dict) else content
    found = (
        addressed_image(part.get("image_url"))
        for part in (content if isinstance(content, list) else [])
        if isinstance(part, dict) and part.get("type") in ("input_image", "image")
    )
    return tuple(image for image in found if image is not None)


def tool_result(
    id: str, payload: dict[str, Any], at: datetime, failed: set[object]
) -> ConversationEvent:
    """A tool's output, with the pictures it gave the agent (`view_image`)."""
    call, output = payload.get("call_id"), payload.get("output")
    error = call in failed or (isinstance(output, dict) and output.get("success") is False)
    call = call if isinstance(call, str) else None
    text, images = output_of(output), images_of(output)
    return ConversationEvent(id, "tool-result", at, text, call=call, error=error, images=images)


class Sent:
    """The pictures the person sent with a message. Codex names them by their paths in its
    `UserMessage` (`local_image`) and gives them as `data:` addresses in the model's copy of
    the message, the `message` it writes just before."""

    def __init__(self) -> None:
        self.copy: tuple[EventImage, ...] = ()

    def see(self, entry: dict[str, Any]) -> None:
        payload = obj(entry.get("payload"))
        if entry.get("type") == "response_item" and payload.get("type") == "message":
            self.copy = images_of(payload.get("content")) if payload.get("role") == "user" else ()

    def person(
        self, id: str, item: dict[str, Any], at: datetime, position: InputPosition | None
    ) -> ConversationEvent:
        content = item.get("content")
        parts = content if isinstance(content, list) else []
        named = any(isinstance(part, dict) and part.get("type") == "local_image" for part in parts)
        images = images_of(parts) or (self.copy if named else ())
        self.copy = ()
        text = words(content).strip()
        return ConversationEvent(id, "person", at, text, position=position, images=images)


def usage_of(payload: dict[str, Any], at: datetime, effort: str | None = None) -> Usage | None:
    reply, model, usage = payload.get("response_id"), payload.get("model"), payload.get("usage")
    if not (isinstance(reply, str) and isinstance(model, str) and isinstance(usage, dict)):
        return None
    names = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
    given, cached, written, output = (
        value if isinstance(value := usage.get(name), int) else 0 for name in names
    )
    fresh = max(0, given - cached - written)
    return Usage(reply, model, fresh, written, cached, output, at, effort=effort)


def obj(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def whole(value: object) -> int | None:
    return value if type(value) is int and value > 0 else None


class Replies:
    """The usage of each reply, with the reasoning effort of the turn it was written in:
    each turn's `turn_context` names its effort, and each record names its turn. Beside it,
    how full the conversation is and the compactions Codex reports."""

    def __init__(self, command: Sequence[str] = ()) -> None:
        self.usage: dict[str, Usage] = {}
        self.efforts: dict[str, str] = {}
        asked = (found for word in command if (found := OWN_LIMIT.fullmatch(word)) is not None)
        self.own_limit = next((int(found[1]) for found in asked), None)
        self.used: int | None = None
        self.window: int | None = None
        self.compactions, self.asked, self.awaiting, self.leaving = 0, 0, False, False
        self.done: dict[int, tuple[int | None, int | None, float]] = {}
        """Each compaction by its number: the tokens before and after it, and when it ended."""
        self.refused: str | None = None

    def take(self, kind: object, payload: dict[str, Any], at: datetime) -> str | None:
        """The reply a `token_usage_record` counts, once kept."""
        turn, effort = payload.get("turn_id"), payload.get("effort")
        effort = effort if isinstance(effort, str) and effort else None
        if kind == "event_msg" and payload.get("type") in ("token_count", "error"):
            self.count(payload)
        elif kind == "compacted":
            self.compactions, self.leaving = self.compactions + 1, True
            self.done[self.compactions] = (self.used, None, anyio.current_time())
        elif kind == "turn_context" and isinstance(turn, str) and effort is not None:
            self.efforts[turn] = effort
        elif kind == "token_usage_record":
            known = self.efforts.get(turn) if isinstance(turn, str) else None
            if (usage := usage_of(payload, at, known)) is not None:
                self.usage[usage.reply] = usage
                return usage.reply
        return None

    def count(self, payload: dict[str, Any]) -> None:
        if payload.get("type") == "error":
            if self.awaiting:
                self.refused = str(payload.get("message") or "Codex reported an error.")
            return
        info = obj(payload.get("info"))
        last = obj(info.get("last_token_usage"))
        used = whole(last.get("input_tokens")) or whole(last.get("total_tokens"))
        self.window = whole(info.get("model_context_window")) or self.window
        self.used = used if used is not None else self.used
        if self.leaving and used is not None:
            before, _, at = self.done[self.compactions]
            self.done[self.compactions], self.leaving = (before, used, at), False

    async def context(self) -> Context | None:
        if self.used is None and self.window is None:
            return None
        limit = None if self.window is None else self.window * 9 // 10
        if limit is not None and self.own_limit is not None:
            limit = min(limit, self.own_limit)
        return Context(self.used, self.window, limit)

    def expect(self) -> None:
        """Begin to look for the compaction asked for now."""
        self.asked, self.refused, self.awaiting = self.compactions, None, True

    async def finished(
        self, change: Change, typed: ChangeOutcome, ended: Callable[[], bool]
    ) -> ChangeOutcome:
        """A change's outcome; for a compaction once typed, its end."""
        if change.kind != "compaction" or typed.result != "applied":
            return typed
        return await self.compacted(ended)

    async def compacted(self, ended: Callable[[], bool]) -> ChangeOutcome:
        """The end of the compaction asked for: the tokens before and after it once Codex
        counts what it left, or the error it reported."""
        try:
            with anyio.move_on_after(COMPACTING):
                while not ended():
                    if (done := self.done.get(self.asked + 1)) is not None:
                        before, after, at = done
                        if after is not None or anyio.current_time() - at >= COUNTED:
                            return ChangeOutcome("applied", before=before, after=after)
                    if self.refused is not None:
                        return ChangeOutcome("refused", f"Codex said: {self.refused}")
                    await anyio.sleep(LOOK)
                return ChangeOutcome("failed", "Codex ended before it had compacted.")
            return ChangeOutcome("failed", "Codex did not finish compacting in 10 minutes.")
        finally:
            self.awaiting = False

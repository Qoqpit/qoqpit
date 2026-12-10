"""Read Copilot's conversation, activity, usage and context from its event log.

How full the conversation is comes from each `session.usage_record` of the main agent, as the
Ona cockpit reads it: the request's input and the prompt budget Copilot names with it, or what
a `session.compaction_complete` left. Copilot compacts by itself at four fifths of that window.
"""

import json
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from typing import Any

import anyio

from qoqpit.plugin_api import (
    Change,
    ChangeOutcome,
    Context,
    ConversationEvent,
    EventImage,
    Usage,
    event_image,
)

FORM_TOOLS = {"ask_user", "exit_plan_mode"}
MAIN = ("", "")
COMPACTING, LOOK = 600.0, 0.5
"""Seconds a compaction may take, and between two looks for its end."""
ASSETS = 64
"""The most pictures kept for the messages and tool results that name them."""


def obj(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def string(value: object) -> str:
    return value if isinstance(value, str) else ""


def decode(line: bytes) -> dict[str, Any]:
    with suppress(ValueError):
        return obj(json.loads(line))
    return {}


def count(value: object) -> int:
    return max(0, value) if type(value) is int else 0


def whole(value: object) -> int | None:
    return value if type(value) is int and value > 0 else None


def moment(value: object) -> datetime | None:
    with suppress(ValueError):
        at = datetime.fromisoformat(string(value))
        return at if at.tzinfo is not None else None
    return None


class Log:
    def __init__(self, add: Callable[[ConversationEvent], None]) -> None:
        self.add = add
        self.seen: set[str] = set()
        self.replies: dict[str, Usage] = {}
        self.turn, self.last, self.abort = "", "", ""
        self.working = False
        self.permissions: dict[str, tuple[str, str]] = {}
        self.titles: dict[str, tuple[str, str]] = {}
        """Each open request's title (its `intention`) and the conversation that owns it,
        as `permission.requested` names them, for the approval of its box (`approvals.py`)."""
        self.cancelled: set[str] = set()
        self.questions: set[str] = set()
        self.used: int | None = None
        self.window: int | None = None
        self.compactions = self.asked = 0
        self.done: dict[int, tuple[int | None, int | None, str | None]] = {}
        """Each compaction by its number: the tokens before and after it, or why it failed."""
        self.assets: dict[str, EventImage] = {}
        """The pictures Copilot logged (`session.binary_asset`), by their asset's id."""

    def take(self, raw: bytes) -> datetime | None:
        entry = decode(raw)
        id, kind = string(entry.get("id")), entry.get("type")
        if not id or id in self.seen or (at := moment(entry.get("timestamp"))) is None:
            return None
        self.seen.add(id)
        data = obj(entry.get("data"))
        if kind == "session.binary_asset" and data.get("type") == "image":
            self.asset(data)
        if kind == "session.usage_record":
            self.usage(id, at, obj(data.get("usage")), is_subagent=bool(entry.get("agentId")))
        if not entry.get("agentId"):
            self.measure(kind, data)
        owner = (string(entry.get("agentId")), string(data.get("parentToolCallId")))
        self.permission(kind, data, owner)
        if entry.get("agentId") or data.get("parentToolCallId"):
            return at
        self.activity(id, kind, data)
        self.words(id, kind, at, data)
        return at

    def usage(self, id: str, at: datetime, data: dict[str, Any], *, is_subagent: bool) -> None:
        if model := string(data.get("model")):
            total, read, written, output = (
                count(data.get(key))
                for key in ("inputTokens", "cacheReadTokens", "cacheWriteTokens", "outputTokens")
            )
            fresh, effort = max(0, total - read - written), string(data.get("reasoningEffort"))
            self.replies[id] = Usage(
                id,
                model,
                fresh,
                written,
                read,
                output,
                at,
                is_subagent=is_subagent,
                effort=effort or None,
            )

    def asset(self, data: dict[str, Any]) -> None:
        if (image := event_image(data.get("mimeType"), data.get("data"))) is not None:
            self.assets.pop(id := string(data.get("assetId")), None)
            self.assets[id] = image
            while len(self.assets) > ASSETS:
                del self.assets[next(iter(self.assets))]

    def images(self, parts: object) -> tuple[EventImage, ...]:
        """The pictures that attachments or a tool's results name by their asset."""
        listed = parts if isinstance(parts, list) else []
        named = (string(obj(part).get("assetId")) for part in listed)
        return tuple(self.assets[id] for id in named if id in self.assets)

    def measure(self, kind: object, data: dict[str, Any]) -> None:
        if kind == "session.usage_record":
            usage = obj(data.get("usage"))
            self.used = whole(usage.get("inputTokens")) or self.used
            self.window = whole(usage.get("maxPromptTokens")) or self.window
        elif kind == "session.compaction_complete":
            self.compactions += 1
            before, after = whole(data.get("preCompactionTokens")), data.get("postCompactionTokens")
            if data.get("success") is True and type(after) is int:
                self.used, self.window = after, self.window or whole(data.get("tokenLimit"))
                self.done[self.compactions] = (before, after, None)
            else:
                error = data.get("error")
                why = string(error) or string(obj(error).get("message"))
                why = why or string(data.get("outcomeReason"))
                self.done[self.compactions] = (None, None, why or "it did not compact")

    async def context(self) -> Context | None:
        if self.used is None and self.window is None:
            return None
        limit = None if self.window is None else self.window * 4 // 5
        return Context(self.used, self.window, limit)

    def expect(self) -> None:
        """Begin to look for the compaction asked for now."""
        self.asked = self.compactions

    async def finished(
        self, change: Change, typed: ChangeOutcome, ended: Callable[[], bool]
    ) -> ChangeOutcome:
        """A change's outcome; for a compaction once typed, the end Copilot logs."""
        if change.kind != "compaction" or typed.result != "applied":
            return typed
        with anyio.move_on_after(COMPACTING):
            while not ended():
                if (done := self.done.get(self.asked + 1)) is not None:
                    before, after, why = done
                    if why is not None:
                        return ChangeOutcome("refused", f"GitHub Copilot said: {why}")
                    return ChangeOutcome("applied", before=before, after=after)
                await anyio.sleep(LOOK)
            return ChangeOutcome("failed", "GitHub Copilot ended before it had compacted.")
        return ChangeOutcome("failed", "GitHub Copilot did not finish compacting in 10 minutes.")

    def permission(self, kind: object, data: dict[str, Any], owner: tuple[str, str]) -> None:
        match kind:
            case "permission.requested" if request := string(data.get("requestId")):
                self.permissions[request] = owner
                operation = obj(data.get("permissionRequest"))
                title = string(operation.get("intention"))
                kept = self.titles.items()
                self.titles = {id: asked for id, asked in kept if id in self.permissions}
                self.titles[request] = (title, string(data.get("ownerSessionId")))
            case "permission.completed" if request := string(data.get("requestId")):
                self.permissions.pop(request, None)
                self.titles.pop(request, None)
                if obj(data.get("result")).get("kind") == "cancelled":
                    self.cancelled.add(request)
            case "subagent.completed" | "subagent.failed":
                agent, call = owner[0], string(data.get("toolCallId"))
                for request, (child, parent) in list(self.permissions.items()):
                    if (child and child == agent) or (parent and parent == call):
                        del self.permissions[request]

    def activity(self, id: str, kind: object, data: dict[str, Any]) -> None:
        match kind:
            case "assistant.turn_start" | "user.message":
                self.turn, self.last, self.working = id, "", True
            case "session.resume" | "session.shutdown":
                self.working = False
                self.questions.clear()
                self.permissions.clear()
            case "assistant.turn_end" | "assistant.idle" | "session.idle":
                self.working = False
                self.questions.clear()
                self.permissions = {
                    id: owner for id, owner in self.permissions.items() if owner != MAIN
                }
            case "abort" if data.get("reason") == "user_initiated":
                self.abort = self.turn
            case "human_response.recorded" | "tool.execution_complete":
                self.questions.discard(string(data.get("toolCallId")))

    def words(self, id: str, kind: object, at: datetime, data: dict[str, Any]) -> None:
        text = string(data.get("content"))
        match kind:
            case "user.message" if text:
                images = self.images(data.get("attachments"))
                self.add(ConversationEvent(id, "person", at, text, images=list(images)))
            case "assistant.message":
                reply = string(data.get("messageId")) or id
                if text:
                    self.last = text
                    self.add(ConversationEvent(id, "assistant", at, text, reply))
                self.requests(id, at, reply, data.get("toolRequests"))
            case "session.task_complete" if text := string(data.get("summary")):
                self.last = text
                self.add(ConversationEvent(id, "assistant", at, text))
            case "tool.execution_complete" if isinstance(call := data.get("toolCallId"), str):
                result, error = obj(data.get("result")), obj(data.get("error"))
                output = string(result.get("content")) or string(error.get("message"))
                images = self.images(result.get("binaryResultsForLlm"))
                failed = data.get("success") is False
                self.add(
                    ConversationEvent(
                        id, "tool-result", at, output, call=call, error=failed, images=list(images)
                    )
                )

    def requests(self, id: str, at: datetime, reply: str, value: object) -> None:
        for request in value if isinstance(value, list) else ():
            tool, call = (string(obj(request).get(key)) for key in ("name", "toolCallId"))
            if not (tool and call):
                continue
            if tool in FORM_TOOLS:
                self.questions.add(call)
            arguments = obj(request).get("arguments")
            text = json.dumps(arguments if arguments is not None else {}, ensure_ascii=False)
            self.add(ConversationEvent(f"{id}:{call}", "tool-call", at, text, reply, tool, call))

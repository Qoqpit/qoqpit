"""Read Copilot's conversation, activity and usage from its event log."""

import json
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from typing import Any

from qoqpit.plugin_api import ConversationEvent, Usage

FORM_TOOLS = {"ask_user", "exit_plan_mode"}
MAIN = ("", "")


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
        self.cancelled: set[str] = set()
        self.questions: set[str] = set()

    def take(self, raw: bytes) -> datetime | None:
        entry = decode(raw)
        id, kind = string(entry.get("id")), entry.get("type")
        if not id or id in self.seen or (at := moment(entry.get("timestamp"))) is None:
            return None
        self.seen.add(id)
        data = obj(entry.get("data"))
        if kind == "session.usage_record":
            self.usage(id, at, obj(data.get("usage")), is_subagent=bool(entry.get("agentId")))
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

    def permission(self, kind: object, data: dict[str, Any], owner: tuple[str, str]) -> None:
        match kind:
            case "permission.requested" if request := string(data.get("requestId")):
                self.permissions[request] = owner
            case "permission.completed" if request := string(data.get("requestId")):
                self.permissions.pop(request, None)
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
                self.add(ConversationEvent(id, "person", at, text))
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
                self.add(
                    ConversationEvent(
                        id, "tool-result", at, output, call=call, error=data.get("success") is False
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

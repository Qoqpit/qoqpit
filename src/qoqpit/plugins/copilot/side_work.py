"""What GitHub Copilot does beside its answers, from its event log.

A compaction begins with `session.compaction_start`, whose trigger says whether Copilot began
it by itself (`threshold`) or on request, and ends with `session.compaction_complete`, which
names the tokens before and after it; one that failed is forgotten. A `bash` call in `async`
mode starts a shell in the background, which runs until Copilot notes that it completed (a
`system.notification` of the kind `shell_completed`) or the agent stops it (`stop_bash`); the
two are matched by the shell's id where both name one, else by the call's description. A
detached shell, whose end Copilot does not note, is not shown, nor is a subagent, whose end in
the background the log is not known to record. The program's start or resume ends them all.
"""

import json
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from typing import Any

from qoqpit.plugin_api import Background, Compaction, SideWork, Trigger

TRIGGERS: dict[object, Trigger] = {
    "threshold": "auto",
    "auto": "auto",
    "user": "manual",
    "manual": "manual",
}
SHELLS = frozenset({"bash", "powershell"})
STARTS = frozenset({"session.start", "session.resume", "session.shutdown"})
SHELL_ID = re.compile(r"shell ?id\W{0,3}([\w-]+)", re.IGNORECASE)


def obj(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def string(value: object) -> str:
    return value if isinstance(value, str) else ""


def number(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


class SideWorkReader:
    """The compactions and the shells in the background of one Copilot session."""

    def __init__(self) -> None:
        self.seen: set[str] = set()
        self.compaction: Compaction | None = None
        self.calls: dict[str, tuple[str, str, str, datetime]] = {}
        """Each async shell call not returned yet: its shell's id, description, command, start."""
        self.stops: dict[str, str] = {}
        self.running: dict[str, Background] = {}
        self.described: dict[str, str] = {}

    async def side_work(self) -> SideWork:
        return SideWork(self.compaction, tuple(self.running.values()))

    def take(self, raw: bytes) -> None:
        entry: dict[str, Any] = {}
        with suppress(ValueError):
            entry = obj(json.loads(raw))
        id, kind, data = string(entry.get("id")), entry.get("type"), obj(entry.get("data"))
        at = None
        with suppress(ValueError):
            at = datetime.fromisoformat(string(entry.get("timestamp")))
        if not id or id in self.seen or at is None or at.tzinfo is None or entry.get("agentId"):
            return
        self.seen.add(id)
        if kind in STARTS:
            self.running.clear()
        elif kind == "session.compaction_start":
            self.compaction = Compaction(f"compaction-{id}", TRIGGERS.get(data.get("trigger")), at)
        elif kind == "session.compaction_complete":
            self.compacted(id, data, at)
        elif kind == "assistant.message":
            self.requested(data.get("toolRequests"), at)
        elif kind == "tool.execution_complete" and data.get("success") is not False:
            content = string(obj(data.get("result")).get("content"))
            self.returned(string(data.get("toolCallId")), content)
        elif kind == "system.notification":
            self.notified(obj(data.get("kind")))

    def compacted(self, id: str, data: dict[str, Any], at: datetime) -> None:
        under = self.compaction if self.compaction and self.compaction.ended is None else None
        if data.get("success") is not True:
            self.compaction = None if under is not None else self.compaction
            return
        before = number(data.get("preCompactionTokens"))
        after = number(data.get("postCompactionTokens"))
        if under is None:
            under = Compaction(f"compaction-{id}", TRIGGERS.get(data.get("trigger")), None)
        self.compaction = replace(under, ended=at, before=before, after=after)

    def requested(self, requests: object, at: datetime) -> None:
        for request in requests if isinstance(requests, list) else []:
            name, call = string(obj(request).get("name")), string(obj(request).get("toolCallId"))
            given = obj(obj(request).get("arguments"))
            if name in SHELLS and given.get("mode") == "async" and not given.get("detach"):
                shell, described = string(given.get("shellId")), string(given.get("description"))
                self.calls[call] = (shell, described, string(given.get("command")), at)
            elif name == "stop_bash" and (shell := string(given.get("shellId"))):
                self.stops[call] = shell

    def returned(self, call: str, content: str) -> None:
        if call in self.stops:
            self.running.pop(self.stops.pop(call), None)
        elif call in self.calls:
            shell, described, command, began = self.calls.pop(call)
            if not shell and (named := SHELL_ID.search(content)) is not None:
                shell = named[1]
            key = shell or call
            self.running[key] = Background(key, "command", command or described or "shell", began)
            self.described[key] = described

    def notified(self, kind: dict[str, Any]) -> None:
        if kind.get("type") != "shell_completed":
            return
        shell, described = string(kind.get("shellId")), string(kind.get("description"))
        if shell in self.running:
            self.running.pop(shell)
        elif described:
            key = next((key for key in self.running if self.described.get(key) == described), None)
            self.running.pop(key or "", None)


def reading() -> tuple[Callable[[bytes], None], Callable[[], Awaitable[SideWork]]]:
    """A new session's reader of its log's lines, and its `side_work`."""
    reader = SideWorkReader()
    return reader.take, reader.side_work

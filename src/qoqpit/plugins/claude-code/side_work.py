"""What Claude Code does beside its answers, from its hooks and its transcript.

A compaction begins with the `PreCompact` hook, which says whether Claude Code began it by
itself (`auto`) or on request (`manual`), and ends with the transcript's `compact_boundary`,
whose `compactMetadata` names the tokens before and after it and how long it took. One that a
stop, the next prompt or the program's end cuts short before its boundary is forgotten. Its id
comes from its start, so that it reads the same when the session is opened again.

A Bash or Agent call with `run_in_background` returns at once, with the id of what it started
in its result (`toolUseResult`, else the result's words); that runs in the background until a
`<task-notification>` with its `<task-id>` comes, queued or in a user entry, or the agent stops
it (`KillShell`, `TaskStop`). Without that id there is nothing to follow it by, and it is not
shown. What ran before the program last started is gone.
"""

import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from qoqpit.plugin_api import Background, BackgroundKind, Compaction, SideWork, Trigger

BACKGROUND: dict[str, tuple[BackgroundKind, str]] = {
    "Bash": ("command", "command"),
    "Agent": ("subagent", "description"),
    "Task": ("subagent", "description"),
}
"""The tools that start work in the background, its kind and the input that names it."""
STOPPING = {"KillShell": "shell_id", "KillBash": "shell_id", "TaskStop": "task_id"}
TRIGGERS: dict[object, Trigger] = {"auto": "auto", "manual": "manual"}
CUT_SHORT = frozenset({"Stop", "StopFailure", "UserPromptSubmit", "SessionEnd"})
STARTS = frozenset({"startup", "resume"})
NOTIFICATION = re.compile(r"<task-notification>(.*?)</task-notification>", re.DOTALL)
TASK_ID = re.compile(r"<task-id>\s*([^<\s]+)\s*</task-id>")
STARTED = re.compile(r"(?:with ID|agentId):\s*([\w-]+)")
INTERRUPTED = "[Request interrupted by user"
EARLIEST = datetime.min.replace(tzinfo=UTC)


def texts(content: object) -> list[str]:
    if isinstance(content, str):
        return [content]
    parts = content if isinstance(content, list) else []
    return [p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)]


def number(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


class SideWorkReader:
    """The compactions and the background work of one Claude Code session."""

    def __init__(self) -> None:
        self.since = EARLIEST
        """When the program last started; what began before is gone."""
        self.cut = EARLIEST
        """When a compaction under way was last cut short."""
        self.starts: dict[datetime, Trigger | None] = {}
        self.done: dict[datetime | str, Compaction] = {}
        """Each compaction that ended, by its start, or by its boundary where none was seen."""
        self.calls: dict[str, tuple[BackgroundKind, str, datetime]] = {}
        self.stops: dict[str, str] = {}
        self.running: dict[str, Background] = {}

    async def side_work(self) -> SideWork:
        return SideWork(self.compaction(), tuple(self.running.values()))

    def compaction(self) -> Compaction | None:
        newest = max(self.done.values(), key=lambda done: done.ended or EARLIEST, default=None)
        after = max(self.cut, self.since)
        under = [at for at in self.starts if at not in self.done and at > after]
        if under and (newest is None or max(under) > (newest.ended or EARLIEST)):
            at = max(under)
            return Compaction(f"compaction-{at.isoformat()}", self.starts[at], at)
        return newest

    def hook(self, line: dict[str, Any], at: datetime) -> None:
        event = line.get("event")
        if event == "PreCompact":
            self.starts[at] = TRIGGERS.get(line.get("trigger"))
        elif event in CUT_SHORT:
            self.cut = max(self.cut, at)
        elif event == "SessionStart" and line.get("source") in STARTS:
            self.since = max(self.since, at)
            self.running = {id: task for id, task in self.running.items() if task.began >= at}

    def take(self, entry: dict[str, Any], at: datetime) -> None:
        if entry.get("isSidechain") or at < self.since:
            return
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        kind = entry.get("type")
        if kind == "system" and entry.get("subtype") == "compact_boundary":
            self.boundary(entry, at)
        elif kind == "assistant":
            self.calling(content, at)
        elif kind == "user":
            self.returned(entry, content, at)
            self.notified(texts(content))
        elif kind == "queue-operation":
            self.notified(texts(entry.get("content")))
        elif kind == "attachment" and isinstance(attachment := entry.get("attachment"), dict):
            self.notified(texts(attachment.get("prompt")))

    def boundary(self, entry: dict[str, Any], at: datetime) -> None:
        facts = entry.get("compactMetadata")
        facts = facts if isinstance(facts, dict) else {}
        took = number(facts.get("durationMs"))
        length = None if took is None else timedelta(milliseconds=took)
        unended = (start for start in self.starts if start <= at and start not in self.done)
        began = max(unended, default=None)
        key: datetime | str = str(entry.get("uuid")) if began is None else began
        if began is None and length is not None:
            began = at - length
        id = f"compaction-{key.isoformat() if isinstance(key, datetime) else key}"
        trigger = TRIGGERS.get(facts.get("trigger"))
        before, after = number(facts.get("preTokens")), number(facts.get("postTokens"))
        self.done[key] = Compaction(id, trigger, began, at, before, after, length)

    def calling(self, content: object, at: datetime) -> None:
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name, call, given = block.get("name"), block.get("id"), block.get("input")
            given = given if isinstance(given, dict) else {}
            if not isinstance(call, str) or not isinstance(name, str):
                continue
            if name in BACKGROUND and given.get("run_in_background") is True:
                kind, key = BACKGROUND[name]
                label = str(given.get(key) or given.get("description") or name)
                self.calls[call] = (kind, label, at)
            elif name in STOPPING and isinstance(task := given.get(STOPPING[name]), str):
                self.stops[call] = task

    def returned(self, entry: dict[str, Any], content: object, at: datetime) -> None:
        if isinstance(content, list) and any(t.startswith(INTERRUPTED) for t in texts(content)):
            self.cut = max(self.cut, at)
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            call = block.get("tool_use_id")
            if block.get("is_error") is True or not isinstance(call, str):
                continue
            if call in self.stops:
                self.running.pop(self.stops.pop(call), None)
            elif call in self.calls:
                kind, label, began = self.calls.pop(call)
                if (id := self.started(entry, block)) is not None:
                    self.running[id] = Background(id, kind, label, began)

    def started(self, entry: dict[str, Any], block: dict[str, Any]) -> str | None:
        """The id of what a call started in the background, as its result names it."""
        result = entry.get("toolUseResult")
        result = result if isinstance(result, dict) else {}
        for key in ("backgroundTaskId", "agentId"):
            if isinstance(found := result.get(key), str) and found:
                return found
        named = STARTED.search("\n".join(texts(block.get("content"))))
        return None if named is None else named[1]

    def notified(self, words: list[str]) -> None:
        for text in words:
            for notice in NOTIFICATION.findall(text):
                if (task := TASK_ID.search(notice)) is not None:
                    self.running.pop(task[1], None)


Take = Callable[[dict[str, Any], datetime], None]


def reading() -> tuple[Take, Take, Callable[[], Awaitable[SideWork]]]:
    """A new session's readers of its transcript's entries and its hooks' lines, and its
    `side_work`."""
    reader = SideWorkReader()
    return reader.take, reader.hook, reader.side_work

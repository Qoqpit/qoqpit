"""What Codex does beside its answers, from its rollout and its screen.

Codex records a compaction only once it ended, as a `compacted` record followed by a count that
names what it left; its screen shows one under way with how long it has taken so far
(`Compacting context (12s • esc to interrupt)`), which the plugin reads while the agent is
quiet. A compaction in a turn the person's message began is one Codex began by itself, since
`/compact` begins a turn of its own. Its id comes from its turn, so that it reads the same when
the session is opened again. Where Codex records the end of a command it runs in the
background is not established, so none is shown.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from qoqpit.plugin_api import Compaction, SideWork, Trigger

COMPACTING = re.compile(r"Compacting context \((?:(\d+)m )?(\d+)s")
ENDS = frozenset({"task_complete", "turn_aborted"})


def obj(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def string(value: object) -> str:
    return value if isinstance(value, str) else ""


def whole(value: object) -> int | None:
    return value if type(value) is int and value > 0 else None


def moment(value: object) -> datetime:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return datetime.now(UTC)


class SideWorkReader:
    """The compactions of one Codex session."""

    def __init__(self) -> None:
        self.turn, self.number, self.spoke = "", 0, False
        self.used: int | None = None
        self.compaction: Compaction | None = None
        self.began: dict[str, datetime] = {}
        """When the screen first showed each compaction, by its id."""
        self.leaving: datetime | None = None
        """When the compaction whose count after is awaited was recorded."""

    async def side_work(self) -> SideWork:
        return SideWork(self.compaction)

    def trigger(self) -> Trigger:
        return "auto" if self.spoke else "manual"

    def next_id(self) -> str:
        return f"compaction-{self.turn}-{self.number + 1}"

    def under_way(self) -> bool:
        return self.compaction is not None and self.compaction.ended is None

    def take(self, entry: dict[str, Any]) -> None:
        payload, kind = obj(entry.get("payload")), entry.get("type")
        item = payload.get("type") if kind == "event_msg" else None
        if item == "token_count":
            info = obj(payload.get("info"))
            last = obj(info.get("last_token_usage"))
            used = whole(last.get("input_tokens")) or whole(last.get("total_tokens"))
            self.left(used)
            self.used = used if used is not None else self.used
            return
        self.left(None)
        if kind == "compacted":
            self.number += 1
            id = f"compaction-{self.turn}-{self.number}"
            self.compaction = Compaction(id, self.trigger(), self.began.get(id), before=self.used)
            self.leaving = moment(entry.get("timestamp"))
        elif item == "task_started":
            named = string(payload.get("turn_id"))
            named = named or string(obj(payload.get("turn_attribution")).get("turn_id"))
            self.turn, self.number, self.spoke = named or str(entry.get("timestamp")), 0, False
            self.cut()
        elif item in ENDS:
            self.cut()
        elif item == "user_message" or obj(payload.get("item")).get("type") == "UserMessage":
            self.spoke = True

    def left(self, after: int | None) -> None:
        """The end of the compaction recorded last, with the tokens it left where counted."""
        if self.leaving is not None and self.compaction is not None:
            self.compaction = replace(self.compaction, ended=self.leaving, after=after)
        self.leaving = None

    def cut(self) -> None:
        """Forget a compaction under way that the turn's end cut short."""
        if self.under_way():
            self.compaction = None

    def look(self, lines: list[str]) -> None:
        """Note a compaction the screen shows under way."""
        if self.leaving is not None or not lines:
            return
        found = next((match for line in lines if (match := COMPACTING.search(line))), None)
        if found is None:
            return
        id = self.next_id()
        if not self.under_way() or self.compaction is None or self.compaction.id != id:
            seconds = int(found[1] or 0) * 60 + int(found[2])
            began = self.began.setdefault(id, datetime.now(UTC) - timedelta(seconds=seconds))
            self.compaction = Compaction(id, self.trigger(), began)


def reading() -> tuple[
    Callable[[dict[str, Any]], None],
    Callable[[list[str]], None],
    Callable[[], Awaitable[SideWork]],
]:
    """A new session's readers of its rollout's entries and its screen, and its `side_work`."""
    reader = SideWorkReader()
    return reader.take, reader.look, reader.side_work

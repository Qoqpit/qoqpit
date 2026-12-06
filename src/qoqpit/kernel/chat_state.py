"""An open conversation and how it matches a harness event to a waiting message."""

from dataclasses import dataclass, field

import anyio

from qoqpit.kernel.api.table import INVALID_PARAMS, RpcError
from qoqpit.kernel.chat_records import ChatEvent, ChatPage, Kept, line_endings
from qoqpit.kernel.input_confirmation import InputPosition, WaitingInput


@dataclass
class Chat:
    """One session's conversation as the kernel keeps it."""

    kept: Kept
    events: list[ChatEvent] = field(default_factory=list)
    index: dict[str, int] = field(default_factory=dict)
    calls: dict[str, str] = field(default_factory=dict)
    """By a tool call's id: the event that shows it."""
    taken: list[str] = field(default_factory=list)
    """The messages the agent took, in order."""
    inputs: dict[str, WaitingInput] = field(default_factory=dict)
    readonly: bool = False
    lock: anyio.Lock = field(default_factory=anyio.Lock)

    def add(self, event: ChatEvent) -> None:
        self.index[event.id] = len(self.events)
        self.events.append(event)
        if event.kind == "tool" and event.call is not None:
            self.calls.setdefault(event.call, event.id)
        if event.kind == "message" and event.sender.kind in ("person", "session"):
            self.taken.append(event.id)

    def update(self, event: ChatEvent) -> None:
        self.events[self.index[event.id]] = event

    def page(self, limit: int, before: str | None) -> ChatPage:
        end = len(self.events) if before is None else self.index.get(before)
        if end is None:
            raise RpcError(INVALID_PARAMS, "Unknown event", {"before": before})
        start = max(0, end - limit)
        events = self.events[start:end]
        return ChatPage(events=events, more=start > 0, waiting=list(self.kept.waiting))

    def twins(self, text: str) -> list[ChatEvent]:
        """The messages the agent took last, one after another, with this text."""
        run: list[ChatEvent] = []
        for id in reversed(self.taken):
            event = self.events[self.index[id]]
            if line_endings(self.kept.given(event)).strip() != text:
                break
            run.append(event)
        return run[::-1]

    def match(self, text: str, position: InputPosition | None) -> ChatEvent | None:
        for waiting in (*self.kept.waiting, *self.kept.expected):
            pending = self.inputs.get(waiting.id)
            if pending is not None and pending.state == "waiting":
                continue
            boundary = self.kept.checking.get(waiting.id)
            if boundary is not None and not boundary.contains(position):
                continue
            if line_endings(self.kept.given(waiting)).strip() == text:
                return waiting
        return None

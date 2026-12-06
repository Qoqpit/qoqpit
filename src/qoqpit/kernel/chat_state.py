"""An open conversation and how it matches a harness event to a waiting message."""

from dataclasses import dataclass, field, replace

import anyio

from qoqpit.kernel.api.table import INVALID_PARAMS, RpcError
from qoqpit.kernel.chat_records import ChatEvent, ChatPage, Kept, line_endings
from qoqpit.kernel.harnesses import ConversationEvent
from qoqpit.kernel.input_confirmation import InputPosition, WaitingInput, file_boundary
from qoqpit.kernel.places import Place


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
    restored: bool = False
    interrupted: set[str] = field(default_factory=set)
    lock: anyio.Lock = field(default_factory=anyio.Lock)
    reading: anyio.Lock = field(default_factory=anyio.Lock)
    dispatch: anyio.Lock = field(default_factory=anyio.Lock)
    input_ready: anyio.Event = field(default_factory=anyio.Event)

    def wake_input(self) -> None:
        self.input_ready.set()
        self.input_ready = anyio.Event()

    def next_input(self) -> ChatEvent | None:
        if self.interrupted:
            return None
        return next(
            (w for w in self.kept.waiting if self.kept.input_phase.get(w.id) == "held"), None
        )

    def unconfirmed_offer(self, event: ChatEvent) -> bool:
        return (
            event.sender.kind == "session"
            and event.id not in self.kept.native_queue
            and self.kept.input_phase.get(event.id) != "held"
        )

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
        shown = self.timeline()
        end: int | None
        if before is None:
            end = len(shown)
        elif shown is self.events:
            end = self.index.get(before)
        else:
            end = next((index for index, event in enumerate(shown) if event.id == before), None)
        if end is None:
            raise RpcError(INVALID_PARAMS, "Unknown event", {"before": before})
        start = max(0, end - limit)
        events = shown[start:end]
        return ChatPage(events=events, more=start > 0, waiting=list(self.kept.waiting))

    def timeline(self) -> list[ChatEvent]:
        if not self.kept.not_delivered:
            return self.events
        old = sorted(self.kept.not_delivered, key=lambda event: event.at, reverse=True)
        shown: list[ChatEvent] = []
        for event in self.events:
            while old and old[-1].at <= event.at:
                shown.append(old.pop())
            shown.append(event)
        return [*shown, *reversed(old)]

    def twins(self, text: str) -> list[ChatEvent]:
        """The messages the agent took last, one after another, with this text."""
        run: list[ChatEvent] = []
        for id in reversed(self.taken):
            event = self.events[self.index[id]]
            if line_endings(self.kept.given(event)).strip() != text:
                break
            run.append(event)
        return run[::-1]

    def match(
        self, text: str, position: InputPosition | None, *, enqueue: bool = False
    ) -> ChatEvent | None:
        if enqueue and any(
            item.text == text and item.boundary.contains(position) for item in self.kept.abandoned
        ):
            return None
        for waiting in (*self.kept.waiting, *self.kept.expected):
            pending = self.inputs.get(waiting.id)
            if pending is not None and pending.state == "waiting":
                continue
            if self.kept.input_phase.get(waiting.id) == "held":
                continue
            boundary = self.kept.boundary(waiting.id)
            if enqueue and (boundary is None or waiting.id in self.kept.native_queue):
                continue
            if boundary is not None and not boundary.contains(position):
                continue
            if line_endings(self.kept.given(waiting)).strip() == text:
                return waiting
        return None


async def observed_position(
    kept: Kept, event: ConversationEvent, place: Place
) -> ConversationEvent:
    position = event.position
    if position is not None and kept.check_identity(line_endings(event.text).strip(), position):
        current = await file_boundary(place, position.path, 1)
        if current is not None and current.size > position.offset:
            return replace(event, position=replace(position, identity=current.identity))
    return event

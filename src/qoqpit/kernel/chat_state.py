"""An open conversation and how it matches a harness event to a waiting message."""

from dataclasses import dataclass, field, replace
from datetime import datetime

import anyio

from qoqpit.kernel.api.table import INVALID_PARAMS, RpcError
from qoqpit.kernel.chat_records import (
    PERSON,
    ChatEvent,
    ChatPage,
    Kept,
    Outgoing,
    Sent,
    line_endings,
)
from qoqpit.kernel.harnesses import ConversationEvent
from qoqpit.kernel.input_confirmation import InputPosition, WaitingInput, file_boundary
from qoqpit.kernel.operation_keys import fingerprint
from qoqpit.kernel.places import Place
from qoqpit.kernel.session_records import refused

SENT_OTHERWISE = (
    "The agent's input box was sent with other text, so the agent may not have this "
    "message. Send it again if the agent did not answer it."
)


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

    def repeated_send(self, id: str, outgoing: Outgoing) -> Sent | None:
        key = outgoing.operation_key
        if key is None or (previous := self.kept.send_operations.get(key)) is None:
            return None
        if previous.intent != fingerprint(outgoing.intent):
            raise refused("the operation key was already used with different input", id=id)
        if waiting := next((row for row in self.kept.waiting if row.id == previous.event), None):
            return Sent(delivery="queued", event=waiting)
        taken = self.kept.taken.get(previous.event)
        if taken is not None and taken in self.index:
            return Sent(delivery="delivered", event=self.events[self.index[taken]])
        raise refused(
            "the result of sending the message is uncertain",
            id=id,
            event=previous.event,
            operation="uncertain",
        )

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

    def sent_otherwise(
        self, position: InputPosition | None, keep: str | None = None
    ) -> tuple[Kept, list[ChatEvent]]:
        """The person's waiting messages whose typing began but whose receipt is uncertain,
        once the input box sent a turn none of them matches after their typing began: the
        box was sent with other text, so they no longer hold the queue and are shown as not
        delivered. The waiting message `keep` that the turn matches is not one of them."""
        kept = self.kept
        gone = [
            row
            for row in kept.waiting
            if row.sender == PERSON
            and row.id != keep
            and row.uncertain
            and (boundary := kept.boundary(row.id)) is not None
            and boundary.contains(position)
        ]
        if not gone:
            return kept, []
        ids = {row.id for row in gone}
        shown = [
            row.model_copy(
                update={
                    "waiting": False,
                    "uncertain": False,
                    "waiting_reason": None,
                    "not_delivered_reason": SENT_OTHERWISE,
                }
            )
            for row in gone
        ]
        update = {
            "waiting": [row for row in kept.waiting if row.id not in ids],
            "not_delivered": [*kept.not_delivered, *shown],
            "checking": {k: v for k, v in kept.checking.items() if k not in ids},
            "input_phase": {k: v for k, v in kept.input_phase.items() if k not in ids},
            "instructions": {k: v for k, v in kept.instructions.items() if k not in ids},
        }
        return kept.model_copy(update=update), shown

    def match_command(
        self, text: str, position: InputPosition | None, at: datetime
    ) -> ChatEvent | None:
        possible = [
            (row, boundary)
            for row in self.kept.waiting
            if at >= row.at
            and self.kept.input_phase.get(row.id) != "held"
            and (boundary := self.kept.boundary(row.id)) is not None
            and boundary.contains(position)
            and line_endings(self.kept.given(row)).strip() == text
        ]
        if len(possible) != 1:
            return None
        row, typed = possible[0]
        # A removed command may own the result, unless the same command was typed again
        # after it: then the result is the one typed last, as a panel on the screen shows.
        if any(
            item.text == text
            and item.boundary.contains(position)
            and item.boundary.size > typed.size
            for item in self.kept.abandoned
        ):
            return None
        return row


async def observed_position(
    kept: Kept, event: ConversationEvent, place: Place
) -> ConversationEvent:
    position = event.position
    if position is not None and kept.check_identity(line_endings(event.text).strip(), position):
        current = await file_boundary(place, position.path, 1)
        if current is not None and current.size > position.offset:
            return replace(event, position=replace(position, identity=current.identity))
    return event


def removable(waiting: ChatEvent) -> bool:
    """A waiting message the person may take back: their own, or another session's whose
    receipt is uncertain, which would otherwise wait until it expires."""
    return waiting.sender == PERSON or waiting.uncertain

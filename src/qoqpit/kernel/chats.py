"""Sessions' conversations: followed from their harnesses, kept, read in parts, given
messages.

A conversation is the harness's events, in order, each with who it is from. A tool's
call and its result are one event, changed when the result comes. The kernel keeps a
copy of every event as it shows it, so that a session's conversation is read until the
session is removed, after its agent has ended and when its harness is gone; an event
the harness gives again, after a restart, is not new.

A message given through the API is shown at once as waiting, with the sender its
caller named, and becomes the harness's event when the agent takes it: the first
waiting message, in the order sent, with the same text, since a harness takes the
messages it is given in that order, each as one event with the text it was given. A
message typed into the session's terminal reads the same as one given through the API:
when a message the agent takes matches no waiting one and follows messages with the
same text of which one was given through the API, it may be any of them, so every one
of them is marked uncertain.

Every new event and every change is published on `kernel.sessions.chat.changed`.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4

import anyio
import anyio.to_thread

from qoqpit.kernel import chat_records
from qoqpit.kernel.api.table import INPUT_UNCERTAIN, INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.chat_records import (
    AGENT,
    KERNEL,
    PERSON,
    AbandonedInput,
    ChatChanged,
    ChatEvent,
    ChatKind,
    ChatPage,
    Kept,
    Sender,
    Sent,
    WaitingRemoved,
    line_endings,
    taken,
    without,
)
from qoqpit.kernel.harnesses import (
    INPUT_RECOVERY,
    ConversationEvent,
    HarnessError,
    HarnessSession,
    WaitingInputSession,
)
from qoqpit.kernel.input_confirmation import (
    FileBoundary,
    InputPosition,
    WaitingInput,
    file_boundary,
)
from qoqpit.kernel.places import InputUncertainError, Place
from qoqpit.kernel.session_records import now, refused

CHAT_CHANGED = "kernel.sessions.chat.changed"

Change = tuple[ChatEvent, str | None]
"""An event to publish, and the waiting message it replaces."""


class Outgoing(NamedTuple):
    """A message to give an agent: its text, as shown, and an instruction for the agent
    alone, given after it."""

    text: str
    instruction: str | None = None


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


@dataclass
class Chats:
    data: Path | None
    publish: Callable[[str, ApiModel], object]
    chats: dict[str, Chat] = field(default_factory=dict)
    _lock: anyio.Lock = field(default_factory=anyio.Lock)

    async def page(self, id: str, limit: int, before: str | None) -> ChatPage:
        return (await self.open(id)).page(limit, before)

    async def open(self, id: str) -> Chat:
        """The session's conversation, read once from what is kept of it."""
        chat = self.chats.get(id)
        if chat is not None:
            return chat
        kept, events = None, list[ChatEvent]()
        if self.data is not None:
            kept, events = await anyio.to_thread.run_sync(chat_records.load, self.data, id)
        read = Chat(kept or Kept(), readonly=self.data is not None and kept is None)
        for event in events:
            read.add(event)
        return self.chats.setdefault(id, read)

    async def _keep(self, id: str, chat: Chat, kept: Kept) -> None:
        """Keep `kept` as what is kept of the conversation, which it becomes once kept."""
        if chat.readonly:
            raise refused("the conversation's waiting messages could not be read", id=id)
        if self.data is not None:
            with anyio.CancelScope(shield=True):
                async with self._lock:
                    await anyio.to_thread.run_sync(chat_records.save, self.data, id, kept)
        chat.kept = kept

    async def _record(self, id: str, changes: list[Change]) -> None:
        """Keep and publish new events and new versions of events."""
        if not changes:
            return
        if self.data is not None:
            events = [event for event, _ in changes]
            with anyio.CancelScope(shield=True):
                async with self._lock:
                    await anyio.to_thread.run_sync(chat_records.append, self.data, id, events)
        for event, replaces in changes:
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=event, replaces=replaces))

    async def follow_beside(
        self,
        id: str,
        session: HarnessSession,
        place: Place,
        other: Callable[[str, HarnessSession], Awaitable[None]],
    ) -> None:
        """Follow the session's conversation beside `other`, until both end; the first
        failure of either stops both."""
        followed = anyio.Event()

        async def follow_chat() -> None:
            try:
                await self.follow(id, session, place)
            finally:
                followed.set()

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(follow_chat)
            await other(id, session)
            await followed.wait()

    async def follow(self, id: str, session: HarnessSession, place: Place) -> None:
        """Follow the session's conversation until its agent ends; then the messages it
        did not take are gone."""
        chat = await self.open(id)
        async for event in session.events():
            await self._take(id, chat, event, place)
        await self._gone(id, chat)

    async def _take(self, id: str, chat: Chat, event: ConversationEvent, place: Place) -> None:
        changes: list[Change] = []
        if event.kind == "tool-result":
            changes = self._result(chat, event)
        elif event.id in chat.index:
            changes = []
        elif event.kind == "person":
            changes = await self._message(id, chat, event, place)
        else:
            changes = [(self._shown(chat, event), None)]
        await self._record(id, changes)

    def _shown(self, chat: Chat, event: ConversationEvent) -> ChatEvent:
        kind: ChatKind = "message"
        if event.kind == "tool-call":
            kind = "tool"
        elif event.kind == "notice":
            kind = "notice"
        shown = ChatEvent(
            id=event.id,
            kind=kind,
            at=event.at,
            sender=KERNEL if kind == "notice" else AGENT,
            text=event.text,
            reply=event.reply,
            tool=event.tool,
            call=event.call,
        )
        chat.add(shown)
        return shown

    def _result(self, chat: Chat, event: ConversationEvent) -> list[Change]:
        call = chat.calls.get(event.call or "")
        if call is None:
            if event.id in chat.index:
                return []
            shown = ChatEvent(id=event.id, kind="tool", at=event.at, sender=AGENT, call=event.call)
            chat.add(shown)
        else:
            shown = chat.events[chat.index[call]]
        result = shown.model_copy(update={"result": event.text, "error": event.error})
        if result == shown:
            return []
        chat.update(result)
        return [(result, None)]

    async def _message(
        self, id: str, chat: Chat, event: ConversationEvent, place: Place
    ) -> list[Change]:
        async with chat.lock:
            if (position := event.position) is not None and chat.kept.check_identity(
                line_endings(event.text).strip(), position
            ):
                current = await file_boundary(place, position.path, 1)
                if current is not None and current.size > position.offset:
                    event = replace(event, position=replace(position, identity=current.identity))
            return await self._receive_message(id, chat, event)

    async def _receive_message(self, id: str, chat: Chat, event: ConversationEvent) -> list[Change]:
        kept, text = chat.kept, line_endings(event.text).strip()
        sender, replaces = kept.senders.get(event.id), None
        waiting = chat.match(text, event.position)
        if sender is None and (possible := chat_records.consume(kept, event, text)) is not None:
            await self._keep(id, chat, possible)
            sender = PERSON
        if sender is None and waiting is not None:
            sender, replaces = waiting.sender, waiting.id
            await self._keep(id, chat, taken(kept, waiting, event.id))
            if (pending := chat.inputs.pop(waiting.id, None)) is not None:
                pending.recorded = True
        twins = [] if sender is not None else chat.twins(text)
        uncertain = any(twin.id in kept.senders for twin in twins)
        changes: list[Change] = []
        if uncertain:
            for twin in twins:
                if not twin.uncertain:
                    marked = twin.model_copy(update={"uncertain": True})
                    chat.update(marked)
                    changes.append((marked, None))
        shown = ChatEvent(
            id=event.id,
            kind="message",
            at=event.at,
            sender=sender or PERSON,
            text=without(event.text, chat.kept.instructions.get(event.id)),
            uncertain=uncertain,
        )
        chat.add(shown)
        return [*changes, (shown, replaces)]

    async def notice(self, id: str, text: str) -> None:
        """Add the kernel's words to the conversation, after its last event."""
        chat = await self.open(id)
        event = ChatEvent(
            id=f"notice-{uuid4().hex}", kind="notice", at=now(), sender=KERNEL, text=text
        )
        chat.add(event)
        await self._record(id, [(event, None)])

    async def send(
        self,
        id: str,
        session: HarnessSession,
        message: str | Outgoing,
        sender: Sender,
        event: str | None = None,
    ) -> Sent:
        """Give the agent a message, shown as waiting from the moment it is given, as the
        event `event` when given; its instruction follows it for the agent only."""
        text, instruction = Outgoing(message) if isinstance(message, str) else message
        chat = await self.open(id)
        waiting = ChatEvent(
            id=event or f"sent-{uuid4().hex}",
            kind="message",
            at=now(),
            sender=sender,
            text=text,
            waiting=True,
        )
        async with chat.lock:
            instructions = dict(chat.kept.instructions)
            if instruction is not None:
                instructions[waiting.id] = instruction
            update = {"waiting": [*chat.kept.waiting, waiting], "instructions": instructions}
            await self._keep(id, chat, chat.kept.model_copy(update=update))
            given = chat.kept.given(waiting)
            pending = None
            if sender.kind == "person" and isinstance(session, WaitingInputSession):
                changed = partial(self._input_changed, id, chat, waiting.id)
                pending = chat.inputs[waiting.id] = WaitingInput(given, changed)
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=waiting))
        try:
            if pending is not None and isinstance(session, WaitingInputSession):
                delivery = await session.send_waiting(pending)
            else:
                delivery = await session.send(given)
        except InputUncertainError as error:
            data = {"id": id, "event": waiting.id, "reason": str(error)}
            raise RpcError(INPUT_UNCERTAIN, INPUT_RECOVERY, data) from error
        except HarnessError as error:
            await self._gone(id, chat, {waiting.id})
            raise refused(f"the agent took no message: {error}", id=id) from error
        visible = waiting.model_copy(update={"uncertain": waiting.id in chat.kept.checking})
        return Sent(delivery=delivery, event=visible)

    async def _input_changed(self, id: str, chat: Chat, event: str, pending: WaitingInput) -> None:
        async with chat.lock:
            kept = chat.kept
            if event not in chat.inputs or event in kept.checking or pending.boundary is None:
                return
            text = line_endings(pending.text).strip()
            pending.ambiguous = any(a.text == text for a in kept.abandoned)
            if pending.state != "uncertain" and not pending.ambiguous:
                return
            updated = [
                w.model_copy(update={"uncertain": True}) if w.id == event else w
                for w in kept.waiting
            ]
            checking = {**kept.checking, event: pending.boundary}
            await self._keep(
                id, chat, kept.model_copy(update={"waiting": updated, "checking": checking})
            )
            shown = next(w for w in updated if w.id == event)
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=shown))

    async def remove_waiting(self, id: str, event: str) -> WaitingRemoved:
        chat = await self.open(id)
        with anyio.CancelScope(shield=True):
            async with chat.lock:
                result = await self._remove_waiting(id, chat, event)
        return result

    async def _remove_waiting(self, id: str, chat: Chat, event: str) -> WaitingRemoved:
        receipt = chat.kept.taken.get(event)
        sender = chat.kept.senders.get(receipt) if receipt is not None else None
        pending = chat.inputs.get(event)
        boundary = chat.kept.checking.get(event)
        if pending is not None and pending.state == "uncertain":
            boundary = pending.boundary
        if (sender is not None and sender.kind == PERSON.kind) or (
            pending is not None and pending.state == "accepted" and boundary is None
        ):
            return WaitingRemoved(
                outcome="alreadyTaken", reason="The agent already has the message."
            )
        if (pending is None and boundary is None) or (
            pending is not None and pending.state not in ("waiting", "uncertain", "accepted")
        ):
            raise refused("This message cannot be taken back from the terminal.", id=id)
        await self._withdraw(id, chat, event, pending, boundary)
        return WaitingRemoved(outcome="removed")

    async def _withdraw(
        self,
        id: str,
        chat: Chat,
        event: str,
        pending: WaitingInput | None,
        boundary: FileBoundary | None,
    ) -> None:
        abandoned = list(chat.kept.abandoned)
        if boundary is not None:
            waiting = next(w for w in chat.kept.waiting if w.id == event)
            abandoned.append(
                AbandonedInput(
                    text=line_endings(chat.kept.given(waiting)).strip(),
                    boundary=boundary,
                    instruction=chat.kept.instructions.get(event),
                )
            )
        status = pending.state if pending is not None else "waiting"
        if pending is not None:
            pending.state = "removing"
        try:
            await self._drop(id, chat, {event}, abandoned=abandoned)
        except BaseException:
            if pending is not None:
                pending.state = status if event in chat.inputs else "removed"
            raise
        if pending is not None:
            pending.state = "removed"

    async def ended(self, id: str) -> None:
        """The session's agent was ended: the messages it did not take are gone."""
        await self._gone(id, await self.open(id))

    async def withdraw(self, id: str, waiting: str) -> None:
        """The waiting message `waiting`, which its harness says it does not hold: gone."""
        await self._gone(id, await self.open(id), {waiting})

    async def aside(self, id: str, copies: set[str]) -> None:
        """The waiting messages `copies`, of a message the agent took in another copy:
        gone from what is shown, and still from their sender when the agent takes one."""
        chat = await self.open(id)
        async with chat.lock:
            moved = [w for w in chat.kept.waiting if w.id in copies]
            await self._drop(id, chat, copies, expected=[*chat.kept.expected, *moved])

    async def _gone(self, id: str, chat: Chat, only: set[str] | None = None) -> None:
        async with chat.lock:
            await self._drop(id, chat, only)

    async def _drop(
        self,
        id: str,
        chat: Chat,
        only: set[str] | None = None,
        *,
        expected: list[ChatEvent] | None = None,
        abandoned: list[AbandonedInput] | None = None,
    ) -> None:
        """The waiting messages `only`, or all with none expected any more: gone."""
        gone = [w for w in chat.kept.waiting if only is None or w.id in only]
        if not gone and (only is not None or not chat.kept.expected):
            return
        left = [w for w in chat.kept.waiting if w not in gone]
        kept = chat.kept.expected if only is not None else []
        expected = kept if expected is None else expected
        held = {w.id for w in [*left, *expected]}
        dropped = {w.id for w in [*chat.kept.waiting, *chat.kept.expected]} - held
        instructions = {k: v for k, v in chat.kept.instructions.items() if k not in dropped}
        checking = {k: v for k, v in chat.kept.checking.items() if k not in dropped}
        update = {
            "waiting": left,
            "expected": expected,
            "instructions": instructions,
            "checking": checking,
        }
        if abandoned is not None:
            update["abandoned"] = abandoned
        await self._keep(id, chat, chat.kept.model_copy(update=update))
        for event_id in dropped:
            chat.inputs.pop(event_id, None)
        for event in gone:
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=event, gone=True))

    async def stop(self, id: str, session: HarnessSession, *, working: bool) -> None:
        """Stop the agent's turn, and note it in the conversation when there was one."""
        await session.stop()
        if working:
            await self.notice(id, "The turn was stopped.")

    async def remove(self, id: str) -> None:
        self.chats.pop(id, None)
        if self.data is not None:
            async with self._lock:
                await anyio.to_thread.run_sync(chat_records.discard, self.data, id)

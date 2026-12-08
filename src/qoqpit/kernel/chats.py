"""Follow conversations, keep their input queues, and publish changes to both.

A transcript event confirms a terminal attempt only at or after its saved boundary.
The kernel keeps the sender and any private instruction separately from the text.
After the agent stops, its conversation can still be read and its queue resumed.
"""

import logging
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path
from uuid import uuid4

import anyio
import anyio.to_thread

from qoqpit.kernel import chat_images, chat_records
from qoqpit.kernel.api.table import INPUT_UNCERTAIN, ApiModel, RpcError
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
    Outgoing,
    Sender,
    Sent,
    WaitingRemoved,
    line_endings,
    taken,
)
from qoqpit.kernel.chat_state import Chat, observed_position
from qoqpit.kernel.chat_store import CHAT_CHANGED, Change, ChatStore
from qoqpit.kernel.data import DataWriter
from qoqpit.kernel.harnesses import (
    ConversationEvent,
    HarnessError,
    HarnessSession,
    InputEventsSession,
    InputValidationSession,
    SessionEndedError,
    TerminalInputSession,
    WaitingInputSession,
)
from qoqpit.kernel.input_confirmation import (
    INPUT_RECOVERY,
    FileBoundary,
    InputPhaseError,
    WaitingInput,
)
from qoqpit.kernel.places import InputUncertainError, Place, PlaceError
from qoqpit.kernel.session_records import now, refused

INPUT_POLL = 0.25
__all__ = ["CHAT_CHANGED", "Chats", "Outgoing"]
log = logging.getLogger(__name__)


@dataclass
class Chats:
    data: Path | None
    publish: Callable[[str, ApiModel], object]
    writer: DataWriter
    chats: dict[str, Chat] = field(default_factory=dict)
    store: ChatStore = field(init=False)
    ready: anyio.Event = field(default_factory=anyio.Event)
    waiting_before: Callable[[str, datetime, Kept], bool] | None = None
    asking: Callable[[str], bool] | None = None
    """Whether the session's agent waits on a question; messages wait for its answer."""

    def __post_init__(self) -> None:
        self.store = ChatStore(self.data, self.publish, self.writer)

    async def page(self, id: str, limit: int, before: str | None) -> ChatPage:
        return (await self.open(id)).page(limit, before)

    async def open(self, id: str) -> Chat:
        """The session's conversation, read once from what is kept of it."""
        chat = self.chats.get(id)
        if chat is None:
            kept, events = None, list[ChatEvent]()
            if self.data is not None:
                kept, events = await anyio.to_thread.run_sync(chat_records.load, self.data, id)
            read = Chat(kept or Kept(), readonly=self.data is not None and kept is None)
            for event in events:
                read.add(event)
            chat = self.chats.setdefault(id, read)
        if not chat.restored:
            async with chat.lock:
                if not chat.restored:
                    await self.store.restore(id, chat)
                    chat.restored = True
        return chat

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
            if isinstance(session, TerminalInputSession):
                tasks.start_soon(self.dispatch, id, session)
            await other(id, session)
            await followed.wait()
            tasks.cancel_scope.cancel()

    async def follow(self, id: str, session: HarnessSession, place: Place) -> None:
        """Follow turns until the agent stops. Keep durable input available for resume."""
        chat = await self.open(id)
        events = (
            session.events_with_input()
            if isinstance(session, InputEventsSession)
            else session.events()
        )
        async for event in events:
            async with chat.reading:
                await self._take(id, chat, event, place)
        if isinstance(session, TerminalInputSession):
            await self.store.stopped(id, chat)
        else:
            await self.store.left(id, chat)

    async def replay_input(self, id: str, session: HarnessSession, place: Place) -> None:
        """Settle transcript evidence before restarting the queue or re-offering messages;
        an agent the kernel does not type to is given what was kept for it, kept if it ended."""
        chat = await self.open(id)
        if isinstance(session, TerminalInputSession):
            if chat.kept.waiting:
                await self.read_input(id, session, place)
            return
        for waiting in await self.store.release_held(id, chat):
            try:
                await session.send(chat.kept.given(waiting))
            except HarnessError as error:
                if not isinstance(error, SessionEndedError):
                    await self._gone(id, chat, {waiting.id})

    async def read_input(self, id: str, session: TerminalInputSession, place: Place) -> bool:
        chat = await self.open(id)
        async with chat.reading:
            try:
                history = await session.input_history()
            except (HarnessError, OSError, PlaceError):
                log.info("Transcript evidence of session %s could not be read", id)
                return False
            if history is None:
                return False
            for event in history:
                await self._take(id, chat, event, place)
        return True

    async def _take(self, id: str, chat: Chat, event: ConversationEvent, place: Place) -> None:
        changes: list[Change] = []
        await self.store.keep_images(id, event)
        if event.kind == "input-accepted":
            await self._native(id, chat, event, place)
        elif event.kind == "tool-result":
            changes = self._result(chat, event)
        elif event.id in chat.index:
            changes = []
        elif event.kind in ("person", "command-result"):
            await self._message(id, chat, event, place)
            return
        else:
            changes = [(self._shown(event), None)]
        await self.store.record(id, chat, changes)

    def _shown(self, event: ConversationEvent) -> ChatEvent:
        kind: ChatKind = "message"
        if event.kind == "tool-call":
            kind = "tool"
        elif event.kind == "notice":
            kind = "notice"
        return ChatEvent(
            id=event.id,
            kind=kind,
            at=event.at,
            sender=KERNEL if kind == "notice" else AGENT,
            text=event.text,
            reply=event.reply,
            tool=event.tool,
            call=event.call,
            images=chat_images.shown(event.images),
        )

    def _result(self, chat: Chat, event: ConversationEvent) -> list[Change]:
        call = chat.calls.get(event.call or "")
        if call is None:
            if event.id in chat.index:
                return []
            shown = ChatEvent(id=event.id, kind="tool", at=event.at, sender=AGENT, call=event.call)
        else:
            shown = chat.events[chat.index[call]]
        images = chat_images.shown(event.images)
        update = {"result": event.text, "error": event.error, "images": images}
        result = shown.model_copy(update=update)
        if call is not None and result == shown:
            return []
        return [(result, None)]

    async def _message(self, id: str, chat: Chat, event: ConversationEvent, place: Place) -> None:
        async with chat.lock:
            event = await observed_position(chat.kept, event, place)
            changes = await self._receive_message(id, chat, event)
            await self.store.record(id, chat, changes)

    async def _native(self, id: str, chat: Chat, event: ConversationEvent, place: Place) -> None:
        async with chat.lock:
            if event.id in chat.kept.native_queue.values():
                return
            event = await observed_position(chat.kept, event, place)
            text = line_endings(event.text).strip()
            waiting = chat.match(text, event.position, enqueue=True)
            if waiting is not None:
                native = {**chat.kept.native_queue, waiting.id: event.id}
                visible = waiting.model_copy(update={"uncertain": False, "waiting_reason": None})
                update = {
                    "waiting": [visible if w is waiting else w for w in chat.kept.waiting],
                    "native_queue": native,
                }
                await self.store.keep(id, chat, chat.kept.model_copy(update=update))
                chat.interrupted.discard(waiting.id)
                if visible != waiting:
                    self.publish(CHAT_CHANGED, ChatChanged(session=id, event=visible))

    async def _receive_message(self, id: str, chat: Chat, event: ConversationEvent) -> list[Change]:
        kept, text = chat.kept, line_endings(event.text).strip()
        sender, replaces = kept.senders.get(event.id), None
        if sender is not None:
            replaces = next(
                (offer for offer, receipt in kept.taken.items() if receipt == event.id), None
            )
        command = event.kind == "command-result"
        waiting = (
            chat.match_command(text, event.position, event.at)
            if command
            else chat.match(text, event.position)
        )
        if (
            not command
            and sender is None
            and (possible := chat_records.consume(kept, event, text)) is not None
        ):
            await self.store.keep(id, chat, possible)
            sender = PERSON
        if sender is None and waiting is not None:
            sender, replaces = waiting.sender, waiting.id
            await self.store.keep(id, chat, taken(kept, waiting, event.id))
            chat.interrupted.discard(waiting.id)
            if (pending := chat.inputs.pop(waiting.id, None)) is not None:
                pending.recorded = True
        if command and sender is None:
            return []
        twins = [] if sender is not None else chat.twins(text)
        uncertain = any(twin.sender.kind == "session" or twin.id in kept.senders for twin in twins)
        changes: list[Change] = []
        if uncertain:
            for twin in twins:
                if not twin.uncertain:
                    marked = twin.model_copy(update={"uncertain": True})
                    changes.append((marked, None))
        shown = ChatEvent(
            id=event.id,
            kind="message",
            at=event.at,
            sender=sender or PERSON,
            uncertain=uncertain,
            result=event.result,
            error=event.error,
            **chat_records.message_parts(chat.kept, event),
        )
        return [*changes, (shown, replaces)]

    async def notice(self, id: str, text: str, *, key: str | None = None) -> None:
        """Add the kernel's words to the conversation, after its last event."""
        chat = await self.open(id)
        event = ChatEvent(
            id=f"notice-{key or uuid4().hex}", kind="notice", at=now(), sender=KERNEL, text=text
        )
        if key is not None and event.id in chat.index:
            return
        await self.store.record(id, chat, [(event, None)])

    async def retried(self, id: str, outgoing: Outgoing) -> Sent | None:
        chat = await self.open(id)
        async with chat.lock:
            return chat.repeated_send(id, outgoing)

    async def send(
        self,
        id: str,
        session: HarnessSession,
        message: str | Outgoing,
        sender: Sender,
        event: str | None = None,
    ) -> Sent:
        outgoing = Outgoing(message) if isinstance(message, str) else message
        chat = await self.open(id)
        waiting = chat_records.waiting(event or f"sent-{uuid4().hex}", outgoing, sender)
        managed = isinstance(session, TerminalInputSession)
        try:
            if managed and isinstance(session, InputValidationSession):
                session.check_chat_input(outgoing.given)
            async with chat.dispatch if managed else nullcontext():
                previous = await self.store.enqueue(id, chat, waiting, outgoing, managed=managed)
                if previous is not None:
                    return previous
                if managed and isinstance(session, TerminalInputSession):
                    delivery = "queued"
                    if (
                        self.ready.is_set()
                        and chat.next_input() == waiting
                        and self._turn(id, chat, waiting)
                    ):
                        pending = self._pending(id, chat, waiting)
                        delivery = await session.try_input(pending) or "queued"
                elif sender == PERSON and isinstance(session, WaitingInputSession):
                    delivery = await session.send_waiting(self._pending(id, chat, waiting))
                else:
                    delivery = await session.send(chat.kept.given(waiting))
        except InputPhaseError:
            if not managed:
                raise
            delivery = "queued"
        except InputUncertainError as error:
            data = {"id": id, "event": waiting.id, "reason": str(error)}
            raise RpcError(INPUT_UNCERTAIN, INPUT_RECOVERY, data) from error
        except HarnessError as error:
            await self._gone(id, chat, {waiting.id})
            raise refused(f"the agent took no message: {error}", id=id) from error
        visible = next((row for row in chat.kept.waiting if row.id == waiting.id), waiting)
        return Sent(delivery=delivery, event=visible)

    async def retain(self, id: str, text: str, sender: Sender, event: str) -> None:
        """Keep `text` waiting for a session whose agent does not run, for its next run."""
        chat = await self.open(id)
        async with chat.dispatch:
            await self.store.retain(id, chat, text, sender, event)
        chat.wake_input()

    def _pending(self, id: str, chat: Chat, waiting: ChatEvent) -> WaitingInput:
        if (pending := chat.inputs.get(waiting.id)) is None:
            kept, text = chat.kept, chat.kept.given(waiting)
            changed = partial(self.store.input_changed, id, chat, waiting.id)
            pending = chat.inputs[waiting.id] = WaitingInput(text, changed)
            pending.pasted_before = any(
                kept.boundary(copy.id) is not None and kept.given(copy) == text
                for copy in kept.expected
            )
        return pending

    async def dispatch(self, id: str, session: TerminalInputSession) -> None:
        chat = await self.open(id)
        await self.ready.wait()
        while True:
            async with chat.dispatch:
                ready, waiting = chat.input_ready, chat.next_input()
                if waiting is not None and self._turn(id, chat, waiting):
                    try:
                        await session.try_input(self._pending(id, chat, waiting))
                    except InputUncertainError:
                        await self.notice(id, INPUT_RECOVERY)
                    except SessionEndedError:
                        return
                    except OSError:
                        log.warning("Could not keep input for session %s", id)
                    except HarnessError:
                        await self._gone(id, chat, {waiting.id})
            if waiting is None:
                await ready.wait()
            else:
                with anyio.move_on_after(INPUT_POLL):
                    await ready.wait()

    def _turn(self, id: str, chat: Chat, waiting: ChatEvent) -> bool:
        if self.asking is not None and self.asking(id):
            return False
        return self.waiting_before is None or not self.waiting_before(id, waiting.at, chat.kept)

    async def remove_waiting(self, id: str, event: str) -> WaitingRemoved:
        chat = await self.open(id)
        with anyio.CancelScope(shield=True):
            async with chat.lock:
                result = await self._remove_waiting(id, chat, event)
        return result

    async def _remove_waiting(self, id: str, chat: Chat, event: str) -> WaitingRemoved:
        if (old := next((w for w in chat.kept.not_delivered if w.id == event), None)) is not None:
            kept = [w for w in chat.kept.not_delivered if w is not old]
            await self.store.keep(id, chat, chat.kept.model_copy(update={"not_delivered": kept}))
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=old, gone=True))
            return WaitingRemoved(outcome="removed")
        receipt = chat.kept.taken.get(event)
        sender = chat.kept.senders.get(receipt) if receipt is not None else None
        pending = chat.inputs.get(event)
        boundary = chat.kept.checking.get(event)
        if pending is not None and pending.state == "uncertain":
            boundary = pending.boundary
        waiting = next((w for w in chat.kept.waiting if w.id == event and w.sender == PERSON), None)
        if (
            sender == PERSON
            or (waiting is not None and event in chat.kept.native_queue)
            or (
                waiting is not None
                and pending is not None
                and pending.state == "accepted"
                and boundary is None
            )
        ):
            return WaitingRemoved(
                outcome="alreadyTaken", reason="The agent already has the message."
            )
        held = chat.kept.input_phase.get(event) == "held"
        if (pending is None and boundary is None and not held) or (
            pending is not None and pending.state not in ("waiting", "uncertain", "accepted")
        ):
            raise refused("This message cannot be taken back from the terminal.", id=id)
        if waiting is None:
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
                    files=waiting.files,
                )
            )
        status = pending.state if pending is not None else "waiting"
        if pending is not None:
            pending.state = "removing"
        try:
            await self.store.drop(id, chat, {event}, abandoned=abandoned)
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
        await self._gone(id, await self.open(id), {waiting})

    async def aside(self, id: str, copies: set[str]) -> None:
        """The waiting messages `copies`, of a message the agent took in another copy:
        gone from what is shown, and still from their sender when the agent takes one."""
        chat = await self.open(id)
        async with chat.lock:
            moved = [w for w in chat.kept.waiting if w.id in copies]
            await self.store.drop(id, chat, copies, expected=[*chat.kept.expected, *moved])

    async def prune_receipts(self, id: str, messages: set[str]) -> None:
        await self.store.prune_receipts(id, await self.open(id), messages)

    async def _gone(self, id: str, chat: Chat, only: set[str] | None = None) -> None:
        async with chat.lock:
            await self.store.drop(id, chat, only)

    async def stop(self, id: str, session: HarnessSession, *, working: bool) -> None:
        """Stop the agent's turn, and note it in the conversation when there was one."""
        await session.stop()
        if working:
            await self.notice(id, "The turn was stopped.")

    async def remove(self, id: str) -> None:
        def accept(_: None) -> None:
            self.chats.pop(id, None)

        await self.store.discard(id, accept)

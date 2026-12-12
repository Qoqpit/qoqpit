"""Keep a conversation's events, active rows and completed receipts."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import anyio
import anyio.to_thread

from qoqpit.kernel import chat_images, chat_records
from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.chat_files import ChatFile
from qoqpit.kernel.chat_records import (
    BOX_HAS_TEXT,
    KERNEL,
    AbandonedInput,
    ChatChanged,
    ChatEvent,
    Kept,
    Outgoing,
    Sender,
    SendOperation,
    Sent,
    line_endings,
)
from qoqpit.kernel.chat_state import Chat
from qoqpit.kernel.data import DataWriter, KeptFiles
from qoqpit.kernel.event_images import EventImage
from qoqpit.kernel.harnesses import (
    ConversationEvent,
    HarnessError,
    HarnessSession,
    SessionEndedError,
)
from qoqpit.kernel.input_confirmation import InputPosition, LocalResult, WaitingInput
from qoqpit.kernel.message_records import CHAT_EVENT, attempt_of
from qoqpit.kernel.operation_keys import fingerprint
from qoqpit.kernel.session_records import now, refused

CHAT_CHANGED = "kernel.sessions.chat.changed"

Change = tuple[ChatEvent, str | None]
"""An event to publish, and the waiting message it replaces."""


@dataclass
class ChatStore:
    data: Path | None
    publish: Callable[[str, ApiModel], object]
    writer: DataWriter
    lock: anyio.Lock = field(default_factory=anyio.Lock)
    images: dict[str, dict[str, bytes]] = field(default_factory=dict)
    """By session, the pictures of a conversation kept in memory only, by their digest."""

    async def sent_otherwise(
        self, id: str, chat: Chat, position: InputPosition | None, keep: str | None = None
    ) -> None:
        """Stop waiting for uncertain messages the input box was sent without."""
        kept, shown = chat.sent_otherwise(position, keep)
        if not shown:
            return
        await self.keep(id, chat, kept)
        for row in shown:
            chat.inputs.pop(row.id, None)
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=row))
        chat.wake_input()

    async def keep(self, id: str, chat: Chat, kept: Kept) -> None:
        """Keep `kept` as what is kept of the conversation, which it becomes once kept."""
        if chat.readonly:
            raise refused("the conversation's waiting messages could not be read", id=id)

        def accept(_: None) -> None:
            chat.kept = kept
            chat.wake_input()

        if self.data is None:
            accept(None)
        else:
            await self._write(partial(chat_records.save, self.data, id, kept), accept)

    async def _write(
        self, write: Callable[[KeptFiles], None], accept: Callable[[None], None]
    ) -> None:
        with anyio.CancelScope(shield=True):
            async with self.lock:
                await self.writer.commit(write, accept=accept)

    async def enqueue(
        self, id: str, chat: Chat, waiting: ChatEvent, outgoing: Outgoing, *, managed: bool
    ) -> Sent | None:
        async with chat.lock:
            if previous := chat.repeated_send(id, outgoing):
                return previous
            kept = chat.kept
            instructions = dict(kept.instructions)
            if outgoing.instruction is not None:
                instructions[waiting.id] = outgoing.instruction
            phase = dict(kept.input_phase)
            if managed:
                phase[waiting.id] = "held"
            operations = dict(kept.send_operations)
            if outgoing.operation_key is not None:
                intent = fingerprint(outgoing.intent)
                operations[outgoing.operation_key] = SendOperation(intent=intent, event=waiting.id)
            update = {
                "waiting": sorted([*kept.waiting, waiting], key=lambda event: event.at),
                "instructions": instructions,
                "input_phase": phase,
                "send_operations": operations,
            }
            await self.keep(id, chat, kept.model_copy(update=update))
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=waiting))
        return None

    async def retain(self, id: str, chat: Chat, text: str, sender: Sender, event: str) -> None:
        """Keep `text` waiting as `event`, held for the agent's next run."""
        waiting = ChatEvent(
            id=event, kind="message", at=now(), sender=sender, text=text, waiting=True
        )
        await self.enqueue(id, chat, waiting, Outgoing(text), managed=True)

    async def give_held(self, id: str, chat: Chat, session: HarnessSession) -> None:
        """Give an agent the kernel does not type to the rows held for its next run, each
        no longer held, so that the turn it is given in takes it; one it refuses is gone,
        and one an ended agent could not take is kept."""
        async with chat.lock:
            kept = chat.kept
            held = [row for row in kept.waiting if kept.input_phase.get(row.id) == "held"]
            if held:
                phase = {k: v for k, v in kept.input_phase.items() if v != "held"}
                await self.keep(id, chat, kept.model_copy(update={"input_phase": phase}))
        for waiting in held:
            try:
                await session.send(chat.kept.given(waiting))
            except HarnessError as error:
                if not isinstance(error, SessionEndedError):
                    async with chat.lock:
                        await self.drop(id, chat, {waiting.id})

    async def restore(self, id: str, chat: Chat, *, stopped: bool = False) -> None:
        if chat.readonly:
            return
        kept = chat.kept
        for waiting in kept.waiting:
            if waiting.id in chat.index:
                settled = chat.events[chat.index[waiting.id]]
                if settled.result is not None and not settled.waiting:
                    kept = chat_records.taken(kept, waiting, settled.id)
        kept, started = kept.restore_person_input()
        if kept != chat.kept:
            await self.keep(id, chat, kept)
        chat.interrupted = set() if stopped else started

    async def input_changed(self, id: str, chat: Chat, event: str, pending: WaitingInput) -> None:
        async with chat.lock:
            kept = chat.kept
            waiting = next((row for row in kept.waiting if row.id == event), None)
            if waiting is None or chat.inputs.get(event) is not pending:
                pending.state = "removed"
                return
            if (result := pending.local_result) is not None:
                await self._local_result(id, chat, waiting, result)
                return
            shown = waiting
            if pending.state == "uncertain" and pending.shown is not None:
                shown = waiting.model_copy(update={"waiting_reason": pending.shown})
            elif pending.draft_blocked:
                shown = waiting.model_copy(update={"waiting_reason": BOX_HAS_TEXT})
            elif waiting.waiting_reason == BOX_HAS_TEXT:
                shown = waiting.model_copy(update={"waiting_reason": None})
            shown, update = input_update(kept, shown, pending)
            if shown != waiting:
                update["waiting"] = [shown if row is waiting else row for row in kept.waiting]
            if update:
                await self.keep(id, chat, kept.model_copy(update=update))
            if shown != waiting:
                self.publish(CHAT_CHANGED, ChatChanged(session=id, event=shown))

    async def _local_result(
        self, id: str, chat: Chat, waiting: ChatEvent, result: LocalResult
    ) -> None:
        shown = waiting.model_copy(
            update={
                "result": result.text,
                "waiting": result.waiting,
                "uncertain": False,
                "waiting_reason": None,
            }
        )
        if result.waiting:
            await self.keep(
                id,
                chat,
                chat.kept.model_copy(
                    update={
                        "waiting": [shown if row is waiting else row for row in chat.kept.waiting]
                    },
                ),
            )
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=shown))
            return
        # The result's stable id also identifies its waiting row if interrupted between writes.
        if self.data is not None and shown.id not in chat.index:
            await self._write(partial(chat_records.append, self.data, id, [shown]), lambda _: None)
        await self.keep(id, chat, chat_records.taken(chat.kept, waiting, shown.id))
        if shown.id not in chat.index:
            chat.add(shown)
        chat.inputs.pop(waiting.id, None)
        chat.interrupted.discard(waiting.id)
        self.publish(CHAT_CHANGED, ChatChanged(session=id, event=shown, replaces=waiting.id))

    async def stopped(self, id: str, chat: Chat) -> None:
        async with chat.lock:
            previous = {row.id: row for row in chat.kept.waiting}
            await self.restore(id, chat, stopped=True)
            for row in chat.kept.waiting:
                if row != previous[row.id]:
                    self.publish(CHAT_CHANGED, ChatChanged(session=id, event=row))
            unknown = [w for w in chat.kept.waiting if chat.unconfirmed_offer(w)]
            await self.drop(
                id, chat, {w.id for w in unknown}, expected=[*chat.kept.expected, *unknown]
            )
            chat.inputs.clear()

    async def left(self, id: str, chat: Chat) -> None:
        """The agent the kernel gives messages to without typing has ended: the messages it
        did not take are gone, but the kernel's words, which wait, held, for its next run."""
        async with chat.lock:
            words = {row.id for row in chat.kept.waiting if row.sender == KERNEL}
            await self.drop(id, chat, {row.id for row in chat.kept.waiting} - words, expected=[])
            kept = chat.kept
            phase = {**kept.input_phase, **dict.fromkeys(words, "held")}
            if phase != kept.input_phase:
                await self.keep(id, chat, kept.model_copy(update={"input_phase": phase}))

    async def hand_over(self, id: str, chat: Chat) -> None:
        """The agent the waiting messages were given to has ended for good, and what it took
        is kept: the rest wait, held, for the next agent, in their order, with nothing kept
        of its input box or its transcript."""
        async with chat.lock:
            kept = chat.kept
            fresh = {"uncertain": False, "waiting_reason": None, "result": None}
            waiting = [row.model_copy(update=fresh) for row in kept.waiting]
            update = {
                "waiting": waiting,
                "input_phase": {row.id: "held" for row in waiting},
                "checking": {},
                "native_queue": {},
                "expected": [],
                "abandoned": [],
            }
            handed = kept.model_copy(update=update)
            if handed != kept:
                await self.keep(id, chat, handed)
            chat.inputs.clear()
            chat.interrupted.clear()
            for before, row in zip(kept.waiting, waiting, strict=True):
                if row != before:
                    self.publish(CHAT_CHANGED, ChatChanged(session=id, event=row))

    async def record(self, id: str, chat: Chat, changes: list[Change]) -> None:
        """Keep and publish new events and new versions of events."""
        if not changes:
            return
        events = [event for event, _ in changes]

        def accept(_: None) -> None:
            for event in events:
                if event.id in chat.index:
                    chat.update(event)
                else:
                    chat.add(event)

        if self.data is None:
            accept(None)
        else:
            await self._write(partial(chat_records.append, self.data, id, events), accept)
        for event, replaces in changes:
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=event, replaces=replaces))

    async def keep_images(self, id: str, event: ConversationEvent) -> None:
        """Keep the pictures of an event, before the event that names them."""
        await self.keep_pictures(id, event.images)

    async def attach(self, id: str, chat: Chat, file: ChatFile) -> None:
        """Keep a file attached to the session, for its messages to name by its id."""
        async with chat.lock:
            attachments = {**chat.kept.attachments, file.id: file}
            await self.keep(id, chat, chat.kept.model_copy(update={"attachments": attachments}))

    async def keep_pictures(self, id: str, pictures: Iterable[EventImage]) -> None:
        """Keep pictures of the conversation by their digest, each once."""
        if not (images := chat_images.kept(pictures)):
            return
        if self.data is None:
            self.images.setdefault(id, {}).update(images)
        else:
            write = partial(chat_records.keep_images, self.data, id, images)
            await self._write(write, lambda _: None)

    async def image(self, id: str, digest: str) -> bytes | None:
        """A picture of the conversation kept by its digest."""
        if self.data is None:
            return self.images.get(id, {}).get(digest)
        return await anyio.to_thread.run_sync(chat_records.image, self.data, id, digest)

    async def discard(self, id: str, accept: Callable[[None], None]) -> None:
        self.images.pop(id, None)
        if self.data is None:
            accept(None)
        else:
            await self._write(partial(chat_records.discard, self.data, id), accept)

    async def prune_receipts(self, id: str, chat: Chat, messages: set[str]) -> None:
        """Forget settled offer receipts, keeping the log and copies the harness may take."""
        async with chat.lock:
            receipts = {
                offer: event
                for offer, event in chat.kept.taken.items()
                if offer.startswith(CHAT_EVENT) and attempt_of(offer)[0] in messages
            }
            if not receipts or chat.readonly:
                return
            if self.data is None:
                recorded = set(chat.index)
            else:
                path = chat_records.path(self.data, id, chat_records.EVENTS)
                log = await anyio.to_thread.run_sync(chat_records.events, path)
                recorded = {event.id for event in log}
            settled = {offer for offer, event in receipts.items() if event in recorded}
            if settled:
                completed = {attempt_of(offer)[0] for offer in settled}
                waiting = [
                    event
                    for event in chat.kept.waiting
                    if event.id.startswith(CHAT_EVENT) and attempt_of(event.id)[0] in completed
                ]
                if waiting:
                    await self.drop(
                        id,
                        chat,
                        {event.id for event in waiting},
                        expected=[*chat.kept.expected, *waiting],
                    )
                await self.keep(id, chat, chat_records.without_receipts(chat.kept, settled))

    async def drop(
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
        kept = chat.kept.expected if only is not None else []
        expected = kept if expected is None else expected
        if not gone and expected == chat.kept.expected:
            return
        left = [w for w in chat.kept.waiting if w not in gone]
        held = {w.id for w in [*left, *expected]}
        dropped = {w.id for w in [*chat.kept.waiting, *chat.kept.expected]} - held
        instructions = {k: v for k, v in chat.kept.instructions.items() if k not in dropped}
        checking = {k: v for k, v in chat.kept.checking.items() if k not in dropped}
        update = {
            "waiting": left,
            "expected": expected,
            "instructions": instructions,
            "checking": checking,
            "input_phase": {k: v for k, v in chat.kept.input_phase.items() if k not in dropped},
            "native_queue": {k: v for k, v in chat.kept.native_queue.items() if k not in dropped},
        }
        if abandoned is not None:
            update["abandoned"] = abandoned
        await self.keep(id, chat, chat.kept.model_copy(update=update))
        for event_id in dropped:
            chat.inputs.pop(event_id, None)
        chat.interrupted.difference_update(dropped)
        for event in gone:
            self.publish(CHAT_CHANGED, ChatChanged(session=id, event=event, gone=True))


def input_update(
    kept: Kept, shown: ChatEvent, pending: WaitingInput
) -> tuple[ChatEvent, dict[str, object]]:
    event = shown.id
    phase = kept.input_phase.get(event)
    if pending.state == "waiting":
        if phase is None or phase != pending.boundary:
            return shown, {}
        # The harness explicitly declined to send its first key.
        return shown.model_copy(update={"uncertain": False}), {
            "input_phase": {**kept.input_phase, event: "held"},
            "checking": {key: boundary for key, boundary in kept.checking.items() if key != event},
        }
    update: dict[str, object] = {}
    if phase == "held":
        if pending.boundary is None:
            raise HarnessError("the transcript boundary could not be established")
        update["input_phase"] = {**kept.input_phase, event: pending.boundary}
    if awaiting_receipt(kept, event, pending):
        shown = shown.model_copy(update={"uncertain": True})
        update["checking"] = {**kept.checking, event: pending.boundary}
    return shown, update


def awaiting_receipt(kept: Kept, event: str, pending: WaitingInput) -> bool:
    if pending.boundary is None or event in kept.checking:
        return False
    text = line_endings(pending.text).strip()
    pending.ambiguous = any(earlier.text == text for earlier in kept.abandoned)
    return pending.state == "uncertain" or pending.ambiguous

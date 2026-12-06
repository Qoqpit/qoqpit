"""Keep agent messages and their receipts; offer them through the recipient's chat queue.

Only the sending session's key identifies the sender. The broker keeps one message
record and the chat keeps the evidence for each offer. After restart, an offer whose
handover began without proof goes again with its original message ID. An earlier
copy's late turn still carries its sender. A confirmed session end refuses offers
the recipient never took.
"""

import json
import logging
import math
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import anyio
import anyio.to_thread
from anyio.abc import TaskGroup
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

from qoqpit.kernel import message_records
from qoqpit.kernel.api.table import INPUT_UNCERTAIN, ApiModel, RpcError
from qoqpit.kernel.chat_records import ChatChanged, Kept, Sender
from qoqpit.kernel.chats import Outgoing
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.message_envelopes import COMMAND, FOLDER_VARIABLE, IDENTITY, envelope
from qoqpit.kernel.message_limits import QUEUE_LIMIT, RETENTION_DAYS, prune
from qoqpit.kernel.message_records import (
    CHAT_EVENT,
    Message,
    MessageState,
    Peer,
    attempt_of,
    chat_event,
    message_launch,
    moved,
)
from qoqpit.kernel.places import PLACES, Place
from qoqpit.kernel.record_files import Remainder
from qoqpit.kernel.session_records import SessionInfo, SessionRecord, SessionRemoved, now, refused
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.settings import Setting, Settings

log = logging.getLogger(__name__)

MESSAGES_CHANGED = "kernel.messages.changed"
LOCAL_PLACE = "local"
"""The one place a session gets its message key in, for now."""
RUNS = frozenset({"idle", "working", "waiting"})
ENDED = "the session ended before its agent took it"
LONGEST_WAIT = 30.0
"""Seconds at most between attempts at work that failed, such as a change not kept."""

WorkKind = Literal["deliver", "taken", "gone", "prune", "ready"]
Work = tuple[WorkKind, str, str | None]


@dataclass
class Messages:
    data: Path | None
    sessions: Sessions
    publish: Callable[[str, ApiModel], object]
    settings: Settings
    _queue_limit: Setting[int] = field(init=False)
    _retention_days: Setting[int] = field(init=False)
    address: str | None = None
    """The API's address for agents' message commands, once the kernel is served."""
    messages: dict[str, Message] = field(default_factory=dict)
    _remaining: Remainder = field(default_factory=Remainder)
    _uncertain: set[str] = field(default_factory=set)
    _secret: bytes | None = None
    _lock: anyio.Lock = field(default_factory=anyio.Lock)
    _work: MemoryObjectSendStream[Work] | None = None
    retry: float = 0.5
    """Seconds before work that failed is done again, doubled at each failure."""
    _waits: dict[Work, float] = field(default_factory=dict)
    _retrying: set[Work] = field(default_factory=set)
    commands: dict[str, str] = field(default_factory=lambda: {COMMAND: "message_command.py"})
    """The commands installed for each session beside its identity, by name, with the
    module of `qoqpit.remote` each is."""

    def __post_init__(self) -> None:
        self._queue_limit = self.settings.declare("kernel", QUEUE_LIMIT)
        self._retention_days = self.settings.declare("kernel", RETENTION_DAYS)

    async def load(self) -> None:
        if self.data is not None:
            read = await anyio.to_thread.run_sync(message_records.load, self.data)
            self.messages, self._remaining = read

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Settle what a restart left offered, give every session that runs its message
        command again, and deliver until the context ends. What happens before is read
        from what is kept when it starts."""
        work, received = anyio.create_memory_object_stream[Work](math.inf)
        with work, received:
            self._work = work
            try:
                await self._settle()
                for record in list(self.sessions.records.values()):
                    await self._install_again(record)
                    self._queue("deliver", record.id)
                self._queue("ready", "")
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(self._deliver_all, received, tasks)
                    try:
                        await self.sessions.chats.ready.wait()
                        yield
                    finally:
                        tasks.cancel_scope.cancel()
            finally:
                self._work = None
                self.sessions.chats.ready = anyio.Event()

    def session_changed(self, info: ApiModel) -> None:
        if isinstance(info, SessionInfo) and (info.state in RUNS or info.state == "ended"):
            self._queue("deliver", info.id)

    def session_removed(self, info: ApiModel) -> None:
        if isinstance(info, SessionRemoved):
            self._queue("prune", info.id)

    def chat_changed(self, change: ApiModel) -> None:
        if not isinstance(change, ChatChanged):
            return
        if change.replaces is not None and change.replaces.startswith(CHAT_EVENT):
            self._queue("taken", change.session, change.replaces)
        elif change.gone and change.event.id.startswith(CHAT_EVENT):
            self._queue("gone", change.session, change.event.id)

    def _queue(self, what: WorkKind, session: str, event: str | None = None) -> None:
        if self._work is not None:
            self._work.send_nowait((what, session, event))

    async def _deliver_all(
        self, received: MemoryObjectReceiveStream[Work], tasks: TaskGroup
    ) -> None:
        """Do the work in order; work that fails, as a change that could not be kept, is
        done again after a wait, until it succeeds."""
        async for work in received:
            what, session, event = work
            try:
                if what == "deliver":
                    await self._deliver(session)
                elif what == "ready":
                    self.sessions.chats.ready.set()
                elif what == "prune":
                    async with self._lock:
                        await self._save(self.messages)
                else:
                    await self._returned(what, session, *attempt_of(event or ""))
            except Exception:
                wait = min(self._waits.get(work, self.retry / 2) * 2, LONGEST_WAIT)
                self._waits[work] = wait
                log.exception("messages to session %s: trying again in %.1fs", session, wait)
                if work not in self._retrying:
                    self._retrying.add(work)
                    tasks.start_soon(self._again, work, wait)
            else:
                self._waits.pop(work, None)

    async def _again(self, work: Work, wait: float) -> None:
        await anyio.sleep(wait)
        self._retrying.discard(work)
        if self._work is not None:
            self._work.send_nowait(work)

    async def _settle(self) -> None:
        """Bring each message in line with its recipient's conversation after a restart,
        which may have come between a change of the one and of the other."""
        for message in list(self.messages.values()):
            await self._reconcile(message, restarted=True)

    async def _reconcile(self, message: Message, *, restarted: bool) -> None:
        """Bring the message in line with its recipient's conversation, as a failure or a
        restart between the two may have left them. Offered and taken, it is delivered;
        delivered, its other offers wait no more. Offered and still waiting, it stays
        offered while the kernel runs, since its harness has it, and after a restart as
        long as its durable record says typing had not begun or the transcript confirms
        admission. An interrupted offer without either proof goes again with the same id."""
        once = message.state != "offered" and message.offers == 1
        if (
            message.state in ("queued", "refused")
            or once
            or message.recipient not in self.sessions.records
        ):
            return
        chat = await self.sessions.chats.open(message.recipient)
        kept = chat.kept
        offers = {chat_event(message.id, offer) for offer in range(1, message.offers + 1)}
        if message.state != "offered":
            if offers & {waiting.id for waiting in kept.waiting}:
                await self.sessions.chats.aside(message.recipient, offers)
            return
        if offers & kept.taken.keys():
            await self._took(message.id, message.recipient)
            return
        if message.id in self._uncertain:
            return
        latest = chat_event(message.id, message.offers)
        if any(waiting.id == latest for waiting in kept.waiting):
            if latest in kept.native_queue or kept.input_phase.get(latest) == "held":
                return
            if not restarted and (latest in chat.inputs or latest not in kept.input_phase):
                return
            await self.sessions.chats.aside(message.recipient, {latest})
        await self._change(message.id, "queued")

    async def _deliver(self, session: str) -> None:
        for message in self._to(session, "offered"):
            await self._reconcile(message, restarted=False)
        record = self.sessions.records.get(session)
        if record is None:
            return
        if record.ended is not None:
            for message in self._to(session, "queued"):
                await self._refuse(message.id)
            return
        live = self.sessions.live.get(session)
        if live is None or live.state.activity == "ended":
            return
        for message in self._to(session, "queued"):
            if not await self._offer(message, can_reply=record.place == LOCAL_PLACE):
                return

    async def _offer(self, message: Message, *, can_reply: bool) -> bool:
        sender = self.sessions.records.get(message.sender)
        if sender is None:
            await self._refuse(message.id, "its sender's session was removed")
            return True
        harness = self.sessions.contributions.of(HARNESSES).get(sender.harness)
        name = sender.harness if harness is None else harness.implementation.name
        offers = message.offers + 1
        if await self._change(message.id, "offered", offered=now(), offers=offers) is None:
            return True
        try:
            await self.sessions.send(
                message.recipient,
                Outgoing(envelope(message, sender, name, can_reply=can_reply), at=message.sent),
                Sender(kind="session", session=message.sender),
                chat_event(message.id, offers),
            )
        except RpcError as error:
            reason = (error.data or {}).get("reason", error.message)
            if error.code == INPUT_UNCERTAIN:
                self._uncertain.add(message.id)
                log.info("message %s may have reached its recipient: %s", message.id, reason)
                return False
            log.info("message %s was not given to its recipient: %s", message.id, reason)
            await self._change(message.id, "queued")
            return False
        return True

    async def _returned(
        self, what: Literal["taken", "gone"], session: str, id: str, offer: int
    ) -> None:
        """The recipient's agent took the message, or its harness gave back the latest
        offer of it."""
        message = self.messages.get(id)
        if message is not None and message.recipient != session:
            return
        if what == "taken":
            await self._took(id, session)
        elif message is not None and message.state == "offered" and offer == message.offers:
            record = self.sessions.records.get(session)
            if record is None or record.ended is not None:
                await self._refuse(id)
            elif id not in self._uncertain:
                await self._change(id, "queued")

    async def _took(self, id: str, session: str) -> None:
        """The agent took the message: delivered, and its other offers are no longer shown
        as waiting, while a copy the agent takes later is still from its sender."""
        message = await self._change(id, "delivered", delivered=now())
        if message is None:
            await self.sessions.prune_chat_receipts(session, {id})
            return
        offers = {chat_event(id, offer) for offer in range(1, message.offers + 1)}
        await self.sessions.chats.aside(message.recipient, offers)

    async def _refuse(self, id: str, reason: str = ENDED) -> None:
        await self._change(id, "refused", reason=reason, refused_at=now())

    def _to(self, session: str, state: MessageState) -> list[Message]:
        found = [m for m in self.messages.values() if m.recipient == session and m.state == state]
        return sorted(found, key=lambda message: message.sent)

    def waiting_before(self, session: str, at: datetime, kept: Kept) -> bool:
        """Whether an earlier saved broker message has yet to join this conversation's queue."""
        known = {row.id for row in kept.waiting} | kept.taken.keys()
        return any(
            message.recipient == session
            and message.sent < at
            and (
                message.state == "queued"
                or (
                    message.state == "offered"
                    and message.id not in self._uncertain
                    and chat_event(message.id, message.offers) not in known
                )
            )
            for message in self.messages.values()
        )

    async def _change(self, id: str, state: MessageState, **fields: Any) -> Message | None:
        """Move a message on, as `moved` allows; keep and publish it when it changed."""
        async with self._lock:
            message = self.messages.get(id)
            if message is None:
                return None
            changed = moved(message, state, **fields)
            if changed == message:
                return message
            await self._save({**self.messages, id: changed}, changed)
            if changed.state != "offered":
                self._uncertain.discard(id)
        self.publish(MESSAGES_CHANGED, changed)
        return changed

    async def _save(self, kept: dict[str, Message], changed: Message | None = None) -> None:
        """Keep the messages `kept`, which become the messages only once kept."""
        cutoff = now() - timedelta(days=self.settings.value(self._retention_days))
        kept = await prune(kept, self.sessions, cutoff, changed)
        if kept == self.messages:
            return
        if self.data is not None:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(
                    message_records.save, self.data, kept, self._remaining
                )
        self.messages = kept
        self._uncertain.intersection_update(kept)

    async def install(self, record: SessionRecord, place: Place) -> dict[str, str]:
        """Prepare the session's message command and identity in its place; the variables
        that name them."""
        if place.id != LOCAL_PLACE:
            return {}
        identity = {
            "session": record.id,
            "key": message_records.key(await self._key_secret(make=True), record.id),
            "api": self.address,
        }
        remote = files("qoqpit.remote")
        content = {
            name: remote.joinpath(module).read_bytes() for name, module in self.commands.items()
        }
        content[IDENTITY] = json.dumps(identity).encode()
        folder = await place.prepare(message_launch(record.id), content, list(self.commands))
        return {FOLDER_VARIABLE: folder}

    async def _install_again(self, record: SessionRecord) -> None:
        """Give a session that runs its identity again, with the API's current address."""
        if record.id not in self.sessions.live:
            return
        place = self.sessions.contributions.of(PLACES).get(record.place)
        if place is not None:
            try:
                await self.install(record, place.implementation)
            except Exception as error:  # noqa: BLE001 - one place that fails leaves the other sessions their commands
                log.warning("session %s has no message command: %s", record.id, error)

    async def _key_secret(self, *, make: bool) -> bytes:
        """The secret of message keys, made when the first session needs a key."""
        if self._secret is None:
            found = partial(message_records.secret, self.data, make=make)
            self._secret = await anyio.to_thread.run_sync(found)
        return self._secret or b""

    async def sender(self, key: str) -> SessionRecord:
        """The session the message key names; refused for a key the kernel did not make,
        whose content is never repeated."""
        secret = await self._key_secret(make=False)
        id = message_records.session_of(secret, key) if secret else None
        record = None if id is None else self.sessions.records.get(id)
        if record is None:
            raise refused("the message key names no session")
        if record.ended is not None:
            raise refused("the sending session has ended", session=record.id)
        return record

    def _recipient(self, id: str, sender: SessionRecord) -> SessionRecord:
        record = self.sessions.records.get(id)
        if record is None:
            raise refused(f"there is no session {id}", to=id)
        if record.ended is not None:
            raise refused(f"the session {record.name} has ended", to=id)
        if record.id == sender.id:
            raise refused("a session does not send messages to itself", to=id)
        return record

    async def send(
        self, key: str, to: str, text: str, id: str | None = None, reply_to: str | None = None
    ) -> Message:
        sender = await self.sender(key)
        recipient = self._recipient(to, sender)
        async with self._lock:
            known = self.messages.get(id) if id is not None else None
            if known is not None:
                same = (known.sender, known.recipient, known.text, known.reply_to)
                if same != (sender.id, recipient.id, text, reply_to):
                    raise refused("the id names another message", id=known.id)
                return known
            if id is not None and id in self._remaining.ids:
                raise refused("the id names an unreadable message", id=id)
            limit = self.settings.value(self._queue_limit)
            pending = sum(
                m.recipient == to and m.state in ("queued", "offered")
                for m in self.messages.values()
            )
            if pending >= limit:
                raise refused(f"the message queue for {recipient.name} is full ({limit})", to=to)
            message = Message(
                id=id or str(uuid4()),
                sender=sender.id,
                recipient=recipient.id,
                text=text,
                reply_to=reply_to,
                state="queued",
                sent=now(),
            )
            await self._save({**self.messages, message.id: message}, message)
        self.publish(MESSAGES_CHANGED, message)
        self._queue("deliver", recipient.id)
        return message

    async def _received(self, key: str, id: str, doing: str) -> Message:
        """The message `id` to the session of `key`; refused for anyone else."""
        session = await self.sender(key)
        message = self.messages.get(id)
        if message is None:
            raise refused(f"there is no message {id}", id=id)
        if message.recipient != session.id:
            raise refused(f"only the message's recipient {doing}", id=id)
        return message

    async def reply(self, key: str, to: str, text: str, id: str | None = None) -> Message:
        """Send a reply to the message's sender, linked to it, and mark the message read."""
        original = await self._received(key, to, "replies to it")
        reply = await self.send(key, original.sender, text, id, original.id)
        if original.state in ("offered", "delivered"):
            await self._change(original.id, "read", read=now())
        return reply

    async def read(self, key: str, id: str) -> Message:
        """Mark a message read; nothing is sent to anyone."""
        message = await self._received(key, id, "marks it read")
        if message.state in ("queued", "refused"):
            raise refused(f"the message is {message.state}, not given to the agent", id=id)
        changed = await self._change(id, "read", read=now())
        if changed is None:
            raise refused(f"there is no message {id}", id=id)
        return changed

    def of(self, session: str, *, inbox: bool, search: str | None) -> list[Message]:
        """The session's messages, sent and received, the oldest first."""
        self.sessions.record(session)
        found = [m for m in self.messages.values() if session in (m.sender, m.recipient)]
        if inbox:
            found = [
                m for m in found if m.recipient == session and m.state in ("offered", "delivered")
            ]
        if search:
            found = [m for m in found if search.casefold() in m.text.casefold()]
        return sorted(found, key=lambda message: message.sent)

    def peers(self, session: str | None) -> list[Peer]:
        """The sessions a message can be sent to now: every one not ended."""
        records = sorted(self.sessions.records.values(), key=lambda record: record.created)
        return [
            Peer(
                id=record.id,
                name=record.name,
                harness=record.harness,
                kind=record.kind,
                state=self.sessions.info(record.id).state,
                folder=record.folder,
                can_reply=record.place == LOCAL_PLACE,
            )
            for record in records
            if record.ended is None and record.id != session
        ]

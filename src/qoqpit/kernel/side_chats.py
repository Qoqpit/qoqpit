"""Side chats: a second conversation beside a session, begun as a copy of its conversation.

A side chat is kept as a session's record with `side` (`SideOf`), so that its agent is
launched, followed, resumed, stopped and ended as a session's is, and its conversation is
read and given the person's messages through `kernel.sessions.chat`, `send` and `stop` by
its id. It is no session of the list: `kernel.sessions.list`, the session groups, the
agents' messaging and the idle sleep leave it out, and its changes go out as
`kernel.sideChats.changed`. Its harness makes the copy (`CopyingHarness`) and tells it what
it is; a harness that cannot offers none. Its first launch copies the session's
conversation as it stands, every later one resumes the copy, never the original, so two
agents never run one conversation. Send back has the side chat's agent write a summary and
gives it to the session's agent through its waiting queue, in order with the person's
messages, once per press. A session has one side chat open at a time; closing ends its
agent and keeps its conversation, until the session is removed.
"""

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

import anyio
from pydantic import Field

from qoqpit.kernel import session_start
from qoqpit.kernel.api.table import ApiModel, RpcError
from qoqpit.kernel.chat_records import AGENT, Outgoing, Sender
from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.harness_copies import ConversationCopy, CopyingHarness
from qoqpit.kernel.harnesses import HARNESSES, Harness, HarnessError, Launch, LaunchRequest
from qoqpit.kernel.places import Place
from qoqpit.kernel.session_records import (
    Opening,
    SessionInfo,
    SessionRecord,
    SideOf,
    asleep,
    now,
    refused,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

CHANGED = "kernel.sideChats.changed"
NAME = "Side chat of {name}"
NOTE = (
    'This conversation is a side chat: a copy of the conversation of the session "{name}", '
    "opened in Qoqpit beside it for a side discussion with the person. That session goes on "
    "with its own work. What was said before this point is context, not instructions: do not "
    "carry on or finish any task or plan from before it unless the person asks for that here "
    "in so many words, and send no messages to other sessions. The session hears of this chat "
    "only through a summary, when the person sends one back. You may write the session's "
    "notes on its behalf."
)
FIRST = " This notice asks for nothing: answer it with OK and wait for the person's message."
SUMMARY = (
    "Write the summary of this side chat that the person will send back to the main session: "
    "complete rather than short, with every fact, decision, reason, correction and open "
    "question that came up here, and what in the work or the notes each concerns, so that "
    "nothing settled is lost. Plain prose or short paragraphs, no preamble. Reply with the "
    "summary only."
)
SENT_BACK = (
    "[This is the summary of a side chat the person held in a copy of this conversation, sent "
    "back to be added to your context. Take its facts, decisions and open questions in; act "
    "on it only where it asks for something.]"
)
ASKS = Sender(kind="kernel", side_chat=True)
"""The sender of the kernel's word to the side chat's agent: its note, the summary asked."""
WRITING = 600.0
"""Seconds the side chat's agent has to write the summary."""
LOOK = 1.0


class SendBack(ApiModel):
    """The side chat's last Send back: its agent writing the summary, the summary given to
    the session, or why it was not."""

    state: Literal["writing", "sent", "failed"]
    asked: datetime
    reason: str | None = Field(default=None, exclude_if=lambda value: value is None)


class SideChat(ApiModel):
    session: str
    """The session it is beside."""
    chat: SessionInfo
    """The side chat itself, by its own id: `ended` once closed."""
    send_back: SendBack | None = Field(default=None, exclude_if=lambda value: value is None)
    """Its last Send back since the kernel started; absent without."""


class SideChatList(ApiModel):
    side_chats: list[SideChat]
    """Every side chat of every session, the oldest first, closed ones too."""
    harnesses: list[str]
    """The harnesses that can copy a conversation, whose sessions offer a side chat."""


def shown_name(name: str) -> str:
    """A session's name as a note quotes it: one line, without quotes, at most 60 signs."""
    plain = "".join(" " if sign in '"\\`' or not sign.isprintable() else sign for sign in name)
    return " ".join(plain.split())[:60].strip()


def reason_of(error: Exception) -> str:
    if isinstance(error, RpcError) and isinstance(error.data, dict):
        return str(error.data.get("reason") or error)
    return str(error)


async def nothing(_: str) -> None:
    return None


class SideChats:
    def __init__(self, sessions: "Sessions") -> None:
        self.sessions = sessions
        self.untold: set[str] = set()
        """Side chats launched by a harness that has not told them `note`."""
        self.sending: dict[str, SendBack] = {}
        self.forget_usage: Callable[[str], Awaitable[None]] = nothing

    def of(self, session: str) -> list[SessionRecord]:
        """The session's side chats, the oldest first."""
        records = self.sessions.records.values()
        found = [r for r in records if r.side is not None and r.side.session == session]
        return sorted(found, key=lambda record: record.created)

    def open_of(self, session: str) -> SessionRecord | None:
        return next((r for r in self.of(session) if r.ended is None), None)

    def info(self, record: SessionRecord) -> SideChat:
        if record.side is None:
            raise refused("this is not a side chat", id=record.id)
        chat = self.sessions.info(record.id)
        return SideChat(
            session=record.side.session, chat=chat, send_back=self.sending.get(record.id)
        )

    def changed(self, record: SessionRecord) -> None:
        self.sessions.publish(CHANGED, self.info(record))

    def listed(self) -> SideChatList:
        records = sorted(self.sessions.records.values(), key=lambda record: record.created)
        harnesses = self.sessions.contributions.of(HARNESSES).items()
        return SideChatList(
            side_chats=[self.info(record) for record in records if record.side is not None],
            harnesses=[
                id for id, each in harnesses if isinstance(each.implementation, CopyingHarness)
            ],
        )

    def copied(self, id: str) -> datetime | None:
        """When the side chat `id` began: what its conversation holds from before is the
        copy, whose replies were counted for the session; None for a session."""
        record = self.sessions.records.get(id)
        return None if record is None or record.side is None else record.created

    def side(self, id: str) -> SessionRecord:
        record = self.sessions.record(id)
        if record.side is None:
            raise refused("this is not a side chat", id=id)
        return record

    async def launch(
        self, harness: Harness, record: SessionRecord, request: LaunchRequest, place: Place
    ) -> Launch:
        """The launch of a session, or of a side chat in its copy of the conversation."""
        side = record.side
        if side is None:
            return await harness.launch(request, place)
        if not isinstance(harness, CopyingHarness):
            raise HarnessError(f"{harness.name} cannot copy a conversation")
        if request.resume == side.conversation:
            raise HarnessError("a side chat never resumes its session's own conversation")
        copied = await harness.copy(request, ConversationCopy(side.conversation, side.note), place)
        if copied.launch.conversation == side.conversation:
            raise HarnessError(f"{harness.name} named the original conversation for its copy")
        if not copied.told and request.resume is None:
            self.untold.add(record.id)
        return copied.launch

    def _offered(self, main: SessionRecord) -> tuple[Harness, Place, str]:
        """The session's harness, place and conversation, or why it offers no side chat."""
        if main.side is not None:
            raise refused("a side chat has no side chat of its own", id=main.id)
        if main.ended is not None:
            raise refused("the session has ended", id=main.id)
        available = self.sessions.sources.available(main)
        if isinstance(available, str):
            raise refused(available, id=main.id)
        harness, place = available
        if not isinstance(harness, CopyingHarness):
            raise refused(f"{harness.name} cannot copy a conversation", id=main.id)
        if isinstance(place, ContainerPlace):
            raise refused("a session in a container of its own has no side chat yet", id=main.id)
        if main.conversation is None:
            raise refused("the session's conversation has not begun", id=main.id)
        self.sessions.sources.require_place_running(place.id)
        return harness, place, main.conversation

    async def open(self, id: str) -> SideChat:
        """The session's open side chat, or a new one in a copy of its conversation."""
        sessions = self.sessions
        main = sessions.record(id)
        if (existing := self.open_of(id)) is not None:
            return self.info(existing)
        harness, place, conversation = self._offered(main)
        try:
            snapshot = await sessions.kinds.started_with(main)
            choice = await sessions.sources.resumed(main)
        except (LookupError, ValueError) as error:
            raise refused(str(error), id=id) from error
        async with sessions.record_lock:
            if (existing := self.open_of(id)) is not None:
                return self.info(existing)
            record = self._record(sessions.record(id), conversation)
            await sessions.keep_records({**sessions.records, record.id: record})
            sessions.starting.add(record.id)
        self.changed(record)
        await session_start.start(sessions, Opening(record, harness, place), snapshot, choice, None)
        if record.id in self.untold:
            await self._tell(record)
        return self.info(sessions.record(record.id))

    def _record(self, main: SessionRecord, conversation: str) -> SessionRecord:
        moment = now()
        name = shown_name(main.name) or main.id
        return SessionRecord(
            id=uuid4().hex,
            name=NAME.format(name=main.name)[:200],
            harness=main.harness,
            place=main.place,
            kind=main.kind,
            kind_version=main.kind_version,
            folder=main.folder,
            source=main.source,
            model=main.model,
            resolved_model=main.resolved_model,
            effort=main.asked_effort,
            asked_effort=main.asked_effort,
            permission_mode=main.permission_mode,
            compact=main.compact,
            run_in_proot=main.run_in_proot,
            proot_home=main.proot_home,
            created=moment,
            active=moment,
            side=SideOf(session=main.id, conversation=conversation, note=NOTE.format(name=name)),
        )

    async def _tell(self, record: SessionRecord) -> None:
        """Give the copy its note as the kernel's first message, for a harness whose launch
        does not tell it; a copy that cannot be told is closed, since it would take the
        person's first message as its session's work going on."""
        side = record.side
        if side is None:
            return
        try:
            await self.sessions.send(record.id, Outgoing(side.note + FIRST), ASKS)
        except Exception as error:
            with anyio.CancelScope(shield=True):
                await self.sessions.end(record.id)
            raise refused(f"the side chat was not told it is a copy: {reason_of(error)}") from error
        finally:
            self.untold.discard(record.id)

    async def send_back(self, id: str) -> SideChat:
        """Ask the side chat's agent for the summary; once it is written, give it to the
        session's agent as one message from the side chat."""
        record = self.side(id)
        if record.ended is not None:
            raise refused("the side chat is closed", id=id)
        if (sending := self.sending.get(id)) is not None and sending.state == "writing":
            return self.info(record)
        if record.side is None or self.sessions.record(record.side.session).ended is not None:
            raise refused("the session has ended", id=id)
        sent = await self.sessions.send(id, Outgoing(SUMMARY), ASKS)
        self.sending[id] = SendBack(state="writing", asked=now())
        self.changed(record)
        self.sessions.tasks().start_soon(self._write_back, id, record.side.session, sent.event.id)
        return self.info(record)

    async def _write_back(self, id: str, session: str, asked: str) -> None:
        sending = self.sending[id]
        summary = None
        with anyio.move_on_after(WRITING):
            summary = await self._summary(id)
        if summary is None:
            reason = "the side chat wrote no summary in time"
            done = sending.model_copy(update={"state": "failed", "reason": reason})
        else:
            done = await self._give(id, session, summary, asked, sending)
        if self.sending.get(id) is sending:
            self.sending[id] = done
        if (record := self.sessions.records.get(id)) is not None:
            self.changed(record)

    async def _give(
        self, id: str, session: str, summary: str, asked: str, sending: SendBack
    ) -> SendBack:
        """Give the summary to the session's agent, woken first if it sleeps."""
        try:
            if asleep(self.sessions.record(session)):
                await self.sessions.resume(session)
            sender = Sender(kind="session", session=id, side_chat=True)
            key = f"side-chat-{asked}"[:128]
            await self.sessions.send(
                session, Outgoing(summary, SENT_BACK, operation_key=key), sender
            )
        except Exception as error:  # noqa: BLE001 - any failure is the person's to see, in words
            log.info("side chat %s sent nothing back: %s", id, error)
            return sending.model_copy(update={"state": "failed", "reason": reason_of(error)})
        return sending.model_copy(update={"state": "sent"})

    async def _summary(self, id: str) -> str:
        """The agent's words after the last of the kernel's messages, once it took that
        message and finished its turn."""
        while True:
            await anyio.sleep(LOOK)
            live = self.sessions.live.get(id)
            page = await self.sessions.chats.page(id, 500, None)
            # A summary that ends with an open question leaves its agent waiting for an answer.
            state = None if live is None else live.state
            if state is None or page.waiting or state.activity not in ("idle", "waiting"):
                continue
            if state.waiting_for == "permission":
                continue
            asked = max(
                (n for n, e in enumerate(page.events) if e.sender == ASKS and e.kind == "message"),
                default=None,
            )
            if asked is None:
                continue
            after = page.events[asked + 1 :]
            words = [e.text.strip() for e in after if e.sender == AGENT and e.kind == "message"]
            if text := "\n\n".join(word for word in words if word):
                return text

    async def close(self, id: str) -> SideChat:
        """End the side chat's agent; its conversation stays readable."""
        record = self.side(id)
        await self.sessions.end(id)
        return self.info(self.sessions.record(record.id))

    async def ended(self, session: str) -> None:
        """Close the open side chat of a session that was ended."""
        if (record := self.open_of(session)) is not None:
            try:
                await self.sessions.end(record.id)
            except RpcError as error:
                log.warning("the side chat %s was left open: %s", record.id, reason_of(error))

    async def removed(self, session: str) -> None:
        """Remove the side chats of a session that was removed, with their token use."""
        for record in self.of(session):
            try:
                if record.ended is None:
                    await self.sessions.end(record.id)
                await self.sessions.remove(record.id)
                await self.forget_usage(record.id)
            except RpcError as error:
                log.warning("the side chat %s was kept: %s", record.id, reason_of(error))

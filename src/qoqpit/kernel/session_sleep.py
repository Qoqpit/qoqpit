"""Putting sessions to sleep and waking them, so that a session kept for later holds no
agent process.

A sleep is asked for by the person (`kernel.sessions.sleep`) or by the kernel, once a
session has sat idle for the minutes of `kernel.sessions.idleSleep`. It stays pending, and
can be withdrawn, until the agent's current work has ended: the agent is idle, nothing waits
for it in its conversation's queue, no change of the session is waiting or being made, and
no message from another session is on its way to it. The kernel then ends the agent's
process and keeps the session with its conversation, notes and place in the list, marked
sleeping (`SessionRecord.sleep`), so that the automatic resume after a restart leaves it.
A session whose agent cannot resume its conversation is not put to sleep, with the reason in
its chat; one with nothing said in it yet sleeps without one and wakes to a fresh start.

A wake (`kernel.sessions.wake`) starts the agent again in the session's own conversation, as
a resume does. A message the person sends wakes a sleeping session and is then given to it;
a message from another session wakes one that fell asleep by itself, while one the person
put to sleep keeps it until it is woken, and the sender is told so. A wake its agent set
(`wakes.py`) never wakes a sleeping session, and a session with one does not fall asleep by
itself, nor does one with an unsent message of the person's in a message box
(`kernel.sessions.draft`) or a question waiting for the person.
"""

import hashlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime

import anyio
from anyio.abc import TaskGroup

from qoqpit.kernel.api.table import ApiModel, RpcError
from qoqpit.kernel.message_records import Message
from qoqpit.kernel.messages import MESSAGES_CHANGED, Messages
from qoqpit.kernel.places import PlaceError
from qoqpit.kernel.session_changes import SessionChanges
from qoqpit.kernel.session_end import end_agent
from qoqpit.kernel.session_placement import release, session_worker
from qoqpit.kernel.session_records import (
    SessionInfo,
    SessionRecord,
    Sleep,
    asleep,
    now,
    refused,
)
from qoqpit.kernel.sessions import CHANGED, Sessions
from qoqpit.kernel.settings import Setting

log = logging.getLogger(__name__)

IDLE_SLEEP = Setting(
    name="sessions.idleSleep",
    value_type=int,
    default=60,
    label="Sleep idle sessions after",
    description="An idle session sleeps and wakes when you press Wake or a message "
    "arrives. Choose Off to keep idle sessions awake.",
    choices=(0, 15, 30, 60, 120),
    choice_labels=("Off", "15 minutes", "30 minutes", "60 minutes", "2 hours"),
    order=23,
    section="Sessions",
)
LOOK_EVERY = 30.0
"""Seconds between looks at the sessions for idleness and for sleeps that can begin."""
HELD = (
    "{name} was put to sleep by the person and holds the message until it is woken; it is "
    "given then"
)


def cannot_sleep(reason: str) -> str:
    return f"This session cannot sleep because {reason}. It stays awake."


@dataclass
class Sleeps:
    sessions: Sessions
    messages: Messages
    changes: SessionChanges
    listen: Callable[[str, Callable[[ApiModel], None]], None]
    clock: Callable[[], datetime] = now
    """Now; tests give a clock they move."""
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep
    drafts: dict[str, set[str]] = field(default_factory=dict)
    """By session: the devices whose message box holds an unsent message of the person's."""
    _busy: set[str] = field(default_factory=set)
    _again: set[str] = field(default_factory=set)
    _waking: dict[str, anyio.Lock] = field(default_factory=dict)
    _tasks: TaskGroup | None = None

    def __post_init__(self) -> None:
        self.setting = self.sessions.sources.settings.declare("kernel", IDLE_SLEEP)
        self.listen(CHANGED, self.session_changed)
        self.listen(MESSAGES_CHANGED, self.message_changed)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Look at the sessions every `LOOK_EVERY` seconds while the kernel runs."""
        async with anyio.create_task_group() as tasks:
            self._tasks = tasks
            tasks.start_soon(self._every_look)
            try:
                yield
            finally:
                self._tasks = None
                tasks.cancel_scope.cancel()

    async def _every_look(self) -> None:
        while True:
            await self.look()
            await self.sleep(LOOK_EVERY)

    def soon(self, id: str) -> None:
        """Look at the session in the background, once more after a look under way."""
        if id in self._busy:
            self._again.add(id)
        elif self._tasks is not None:
            self._busy.add(id)
            self._tasks.start_soon(self._looking, id)

    async def _looking(self, id: str) -> None:
        try:
            while True:
                self._again.discard(id)
                await self._look_at(id)
                if id not in self._again:
                    return
        finally:
            self._busy.discard(id)

    def session_changed(self, info: ApiModel) -> None:
        """A session with a sleep pending may fall asleep once its work has ended."""
        if isinstance(info, SessionInfo) and info.sleep is not None:
            self.soon(info.id)

    def message_changed(self, message: ApiModel) -> None:
        """A message for a session that fell asleep by itself wakes it."""
        if isinstance(message, Message) and message.state == "queued":
            self.soon(message.recipient)

    async def look(self) -> None:
        """Look at every session: begin the sleeps that can begin, put the sessions idle
        long enough to sleep, and wake those that fell asleep by themselves and have a
        message waiting."""
        for record in list(self.sessions.records.values()):
            if record.ended is None:
                self.soon(record.id)

    async def _look_at(self, id: str) -> None:
        try:
            record = self.sessions.records.get(id)
            if record is None or record.ended is not None or record.side is not None:
                return
            if record.sleep is None:
                await self._idle(record)
            elif record.sleep.state == "pending":
                await self._settle(record, record.sleep)
            elif record.sleep.by == "idle" and self._messages_for(id):
                await self.wake(id)
        except RpcError as error:
            log.info("session %s did not sleep or wake: %s", id, error.data or error)
        except Exception:
            log.exception("session %s was not looked at for its sleep", id)

    def _messages_for(self, id: str) -> bool:
        return any(
            message.recipient == id and message.state in ("queued", "offered")
            for message in self.messages.messages.values()
        )

    async def working(self, record: SessionRecord) -> bool:
        """Whether the session's agent has work that has not ended."""
        id, sessions = record.id, self.sessions
        live = sessions.live.get(id)
        if live is None or live.replacing or live.state.activity != "idle":
            return True
        if id in sessions.starting or id in sessions.ending or self._messages_for(id):
            return True
        if self.changes.waiting.get(id) or id in self.changes.applying:
            return True
        waiting = (await sessions.chats.open(id)).kept.waiting
        # A command such as `/usage` leaves no turn to confirm it by, so it stays uncertain.
        return any(not (row.uncertain and row.text.startswith("/")) for row in waiting)

    async def refusal(self, record: SessionRecord) -> str | None:
        """Why the session cannot sleep: its agent could not resume its conversation. A
        session with nothing said in it has none to lose."""
        events = (await self.sessions.chats.open(record.id)).events
        unused = not any(event.kind in ("message", "tool") for event in events)
        refusal = self.sessions.resumes.means(record, unused=unused)
        return None if refusal is None else refusal[0]

    async def _idle(self, record: SessionRecord) -> None:
        """Put the session to sleep once it has sat idle for the setting's minutes."""
        minutes = self.sessions.sources.settings.value(self.setting)
        if minutes == 0 or not await self._idle_enough(record, minutes):
            return
        asked = Sleep(state="pending", by="idle", asked=self.clock(), idle=minutes)
        if await self._replace(record.id, None, asked):
            await self._settle(self.sessions.record(record.id), asked)

    async def _idle_enough(self, record: SessionRecord, minutes: int) -> bool:
        live = self.sessions.live.get(record.id)
        if live is None or await self.working(record) or self.drafts.get(record.id):
            return False
        wake = record.wake
        if wake is not None and wake.conversation == record.conversation:
            return False
        quiet = max(live.state.since, record.active)
        return (self.clock() - quiet).total_seconds() >= minutes * 60 and not await self.refusal(
            record
        )

    async def _settle(self, record: SessionRecord, asked: Sleep) -> None:
        """Begin the pending sleep once the agent's work has ended; withdraw one the kernel
        asked for when the session is no longer idle, and one that cannot be, with why."""
        id, sessions = record.id, self.sessions
        if id not in sessions.live and id in sessions.stopped:
            begun = asked.model_copy(update={"state": "sleeping", "since": self.clock()})
            await self._replace(id, asked, begun)
            return
        if asked.by == "idle" and asked.idle is not None:
            if not await self._idle_enough(record, asked.idle):
                await self._replace(id, asked, None)
                return
        elif await self.working(record):
            return
        if (reason := await self.refusal(record)) is not None:
            if await self._replace(id, asked, None):
                await self._refused(record, reason)
            return
        await self._fall_asleep(id, asked)

    async def _fall_asleep(self, id: str, asked: Sleep) -> None:
        """End the agent and keep the session sleeping, while its sleep is still `asked`."""
        sessions = self.sessions
        async with sessions.record_lock:
            record = sessions.record(id)
            if record.sleep != asked or id in sessions.starting or id in sessions.ending:
                return
            sessions.ending.add(id)
        try:
            available = sessions.sources.available(record)
            if isinstance(available, str):
                raise refused(f"the agent did not end: {available}", id=id)
            harness, place = available
            live = sessions.live.get(id)
            worker = await session_worker(sessions, place, record)
            await end_agent(record, harness, worker, live.session if live else None)
            if (live := sessions.live.pop(id, None)) is not None:
                live.scope.cancel()
            sessions.stopped.add(id)
            sessions.reasons.pop(id, None)
            begun = asked.model_copy(update={"state": "sleeping", "since": self.clock()})
            await sessions.update(id, sleep=begun, was_running=False, active=now())
            await self._release(record)
        except (RpcError, PlaceError) as error:
            log.warning("session %s did not fall asleep: %s", id, error)
        finally:
            sessions.ending.discard(id)
            sessions.changed(id)

    async def _release(self, record: SessionRecord) -> None:
        """Let a place that runs the session apart, such as its own container, go."""
        try:
            await release(self.sessions, self.sessions.sources.place(record.place), record)
        except (RpcError, PlaceError) as error:
            log.warning("the place of sleeping session %s was not released: %s", record.id, error)

    async def _refused(self, record: SessionRecord, reason: str) -> None:
        """Say in the session's chat, once for the conversation and reason, why it cannot
        sleep."""
        found = f"{record.conversation}\n{reason}".encode()
        key = f"sleep-refused-{hashlib.sha256(found).hexdigest()[:16]}"
        await self.sessions.chats.notice(record.id, cannot_sleep(reason), key=key)

    async def _replace(self, id: str, old: Sleep | None, new: Sleep | None) -> bool:
        """Keep `new` as the session's sleep while its sleep is still `old`."""
        sessions = self.sessions
        async with sessions.record_lock:
            record = sessions.records.get(id)
            if record is None or record.sleep != old:
                return False
            changed = record.model_copy(update={"sleep": new})
            await sessions.keep_records({**sessions.records, id: changed})
        sessions.changed(id)
        return True

    async def ask(self, id: str) -> SessionInfo:
        """Put the session to sleep once its current work has ended."""
        record = self.sessions.record(id)
        if record.sleep is not None:
            return self.sessions.info(id)
        if record.ended is not None or not self.sessions.runs(id):
            raise refused("the session's agent is not running", id=id)
        if (reason := await self.refusal(record)) is not None:
            await self._refused(record, reason)
            raise refused(cannot_sleep(reason), id=id)
        asked = Sleep(state="pending", by="person", asked=self.clock())
        if await self._replace(id, None, asked):
            self.soon(id)
        return self.sessions.info(id)

    async def wake(self, id: str) -> SessionInfo:
        """Withdraw the session's pending sleep, or start its sleeping agent again in its
        own conversation."""
        sleep = self.sessions.record(id).sleep
        if sleep is not None and sleep.state == "pending":
            await self._replace(id, sleep, None)
            return self.sessions.info(id)
        async with self._waking.setdefault(id, anyio.Lock()):
            if asleep(self.sessions.record(id)):
                return await self.sessions.resume(id)
        return self.sessions.info(id)

    async def woken(self, id: str) -> None:
        """Wake the session if it sleeps, before the person's message is given to it."""
        if asleep(self.sessions.record(id)):
            await self.wake(id)

    def draft(self, id: str, device: str, *, unsent: bool) -> None:
        """Note whether the device's message box holds an unsent message for the session."""
        self.sessions.record(id)
        devices = self.drafts.setdefault(id, set())
        if unsent:
            devices.add(device)
        else:
            devices.discard(device)

    def told(self, message: Message) -> Message:
        """The message as its sender is told of it: held, with why, when its recipient was
        put to sleep by the person."""
        record = self.sessions.records.get(message.recipient)
        sleep = None if record is None else record.sleep
        if record is None or sleep is None or (sleep.state, sleep.by) != ("sleeping", "person"):
            return message
        if message.state != "queued":
            return message
        return message.model_copy(update={"held": HELD.format(name=record.name)})

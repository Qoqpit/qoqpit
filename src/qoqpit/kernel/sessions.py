"""Sessions and their durable records, supervised while the kernel runs."""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import astuple, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import anyio.to_thread
from anyio.abc import TaskGroup, TaskStatus

from qoqpit.kernel import session_records
from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.chat_records import PERSON, Sender, Sent
from qoqpit.kernel.chats import Chats, Outgoing
from qoqpit.kernel.data import DataWriter, KeptFiles
from qoqpit.kernel.harnesses import Harness, HarnessSession, Running, SourceLaunch
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.place_lifecycle import OFFLINE, machine_state
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.record_files import Remainder
from qoqpit.kernel.session_end import discard, end_agent, remove_terminal
from qoqpit.kernel.session_kinds import KindSnapshot, SessionKinds
from qoqpit.kernel.session_records import (
    Live,
    Name,
    NewSession,
    Opening,
    SessionInfo,
    SessionRecord,
    SessionRemoved,
    SessionState,
    StoredLaunch,
    now,
    refused,
    warning,
)
from qoqpit.kernel.session_sources import SessionSources, scrub
from qoqpit.kernel.terminals import Terminals

log = logging.getLogger(__name__)

CHANGED = "kernel.sessions.changed"
REMOVED = "kernel.sessions.removed"


@dataclass
class Sessions:
    data: Path | None
    contributions: Contributions
    publish: Callable[[str, ApiModel], object]
    kinds: SessionKinds
    counting: Callable[[str, HarnessSession], AbstractAsyncContextManager[None]]
    sources: SessionSources
    terminals: Terminals
    writer: DataWriter
    records: dict[str, SessionRecord] = field(default_factory=dict)
    _remaining: Remainder = field(default_factory=Remainder)
    live: dict[str, Live] = field(default_factory=dict)
    starting: set[str] = field(default_factory=set)
    ending: set[str] = field(default_factory=set)
    stopped: set[str] = field(default_factory=set)
    reasons: dict[str, tuple[str, datetime]] = field(default_factory=dict)
    chats: Chats = field(init=False)
    _lock: anyio.Lock = field(default_factory=anyio.Lock)
    _tasks: TaskGroup | None = None

    def __post_init__(self) -> None:
        self.chats = Chats(self.data, self.publish, self.writer)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Read the records and follow the agents that still run until the context ends."""
        if self.data is not None:
            read = anyio.to_thread.run_sync(session_records.load, self.data)
            self.records, self._remaining = await read
        async with anyio.create_task_group() as tasks:
            self._tasks = tasks
            for record in list(self.records.values()):
                if record.ended is None:
                    await self._recover(record)
            try:
                yield
            finally:
                self._tasks = None
                tasks.cancel_scope.cancel()

    async def _keep(self, records: dict[str, SessionRecord]) -> None:
        if (data := self.data) is None:
            self.records = records
            return

        def save(files: KeptFiles) -> None:
            session_records.save(data, records, self._remaining, files)

        def accept(_: None) -> None:
            self.records = records

        await self.writer.commit(save, accept=accept)

    async def _update(self, id: str, **fields: Any) -> SessionRecord:
        """Change fields of the newest record, under the lock, and keep it."""
        async with self._lock:
            record = self.record(id).model_copy(update=fields)
            await self._keep({**self.records, id: record})
            return record

    def info(self, id: str) -> SessionInfo:
        record = self.record(id)
        state: SessionState = "interrupted" if id in self.stopped else "unknown"
        since, reason, waiting_for = record.active, None, None
        live = self.live.get(id)
        place = self.sources.place_states.get(record.place)
        machine = machine_state(self.contributions, record.place)
        if record.ended is not None:
            state, since = "ended", record.ended
        elif machine is not None and machine.phase != "running":
            state = "interrupted" if machine.phase in OFFLINE else "unknown"
            since, reason = machine.since, f"the machine is {machine.phase}"
        elif id in self.starting:
            state = "starting"
        elif live is not None and live.state.activity == "ended":
            state, since, reason = "interrupted", live.state.since, "the agent ended"
        elif place is not None and not place[0].reachable and id not in self.stopped:
            reason, since = place[0].reason, place[1]
        elif live is not None:
            state, since, waiting_for = astuple(live.state)
        elif id in self.reasons:
            reason, since = self.reasons[id]
        fields = record.model_dump(include=set(SessionInfo.model_fields))
        fields["warning"] = warning(record)
        return SessionInfo(
            **fields, state=state, since=since, waiting_for=waiting_for, reason=reason
        )

    def record(self, id: str) -> SessionRecord:
        record = self.records.get(id)
        if record is None:
            raise RpcError(INVALID_PARAMS, "Unknown session", {"id": id})
        return record

    def _changed(self, id: str) -> None:
        if id in self.records:
            self.publish(CHANGED, self.info(id))

    async def create(self, params: NewSession) -> SessionInfo:
        snapshot = None if params.kind is None else await self.kinds.take(params.kind)
        harness_id = params.harness or (snapshot.harness if snapshot else None)
        if harness_id is None:
            raise RpcError(INVALID_PARAMS, "No harness: name one, or a kind that names one")
        harness, place = self.sources.harness(harness_id), self.sources.place(params.place)
        self.sources.require_place_running(place.id)
        choice = await self.sources.choose(harness, place.id, params.source, params.model)
        async with self._lock:
            self.sources.require_place_running(place.id)
            moment = now()
            taken = {session.name for session in self.records.values()}
            record = SessionRecord(
                id=uuid4().hex,
                name=params.name or session_records.default_name(harness.name, taken),
                harness=harness_id,
                place=params.place,
                kind=params.kind,
                kind_version=snapshot.version if snapshot else None,
                folder=params.folder,
                source=choice.source.id,
                model=choice.model,
                created=moment,
                active=moment,
            )
            await self._keep({**self.records, record.id: record})
            self.starting.add(record.id)
        needs = None
        try:
            self._changed(record.id)
            needs = await self.sources.needs(choice, harness.id, place, record.id)
            await self._launch(Opening(record, harness, place), snapshot, needs)
        except (Exception, anyio.get_cancelled_exc_class()) as error:
            with anyio.CancelScope(shield=True):
                await discard(place, record.id)
                async with self._lock:
                    await self._forget_record(record.id)
                    await self.kinds.forget(record.kind_version, self.records)
            self.publish(REMOVED, SessionRemoved(id=record.id))
            if not isinstance(error, Exception):
                raise
            raise refused(scrub(f"the agent did not start: {error}", needs)) from error
        finally:
            self.starting.discard(record.id)
        if params.message is not None:
            await self.send(record.id, params.message)
        self._changed(record.id)
        return self.info(record.id)

    async def _launch(
        self, opening: Opening, snapshot: KindSnapshot | None, source: SourceLaunch | None
    ) -> None:
        record, harness, place = opening.record, opening.harness, opening.place
        login = await self.sources.login_for(record, harness, place)
        request, environment, instructions = await self.kinds.request(place, record, snapshot)
        if record.conversation is not None and record.terminal is not None:
            await remove_terminal(place, record.terminal)
        launch = await harness.launch(replace(request, model=record.model, source=source), place)
        launch = replace(launch, environment={**launch.environment, **environment})
        terminal = None
        if secret := () if source is None else source.secrets.keys():
            self.sources.allow_secrets(place)
        try:
            if harness.capabilities.terminal:
                spec = launch.terminal(record.id, secret=secret)
                with anyio.CancelScope(shield=True):
                    terminal = (await self.terminals.start_in(place, spec, login)).name
            fields: dict[str, Any] = {
                "launch": StoredLaunch.of(launch, secret, record.launch),
                "command_instructions": instructions,
                "terminal": terminal,
                "active": now(),
            }
            if launch.conversation is not None:
                fields["conversation"] = launch.conversation
            updated = await self._update(record.id, **fields)
            await self._open(Opening(updated, harness, place, launch, record.launch is not None))
        except BaseException:
            if terminal is not None:
                with anyio.CancelScope(shield=True):
                    try:
                        await place.end(terminal)
                    except PlaceError:
                        self.stopped.discard(record.id)
            raise

    async def _open(self, opening: Opening) -> None:
        if self._tasks is None:
            raise RuntimeError("sessions are opened only while the kernel runs")
        await self._tasks.start(self._watch, opening)

    async def _watch(self, opening: Opening, *, task_status: TaskStatus[None]) -> None:
        """Keep a session open, following its state, until its agent ends."""
        record, started, mine, ended = opening.record, False, None, False
        if record.launch is None:
            raise RuntimeError(f"session {record.id} was never launched")
        terminal = record.terminal
        order = (
            self.terminals.input_orders.for_terminal(record.place, terminal) if terminal else None
        )
        running = Running(record.id, opening.launch or record.launch.launch(), terminal, order)
        reason = "the agent ended"
        try:
            with anyio.CancelScope() as scope:
                async with (
                    opening.harness.open(running, opening.place) as session,
                    self.counting(record.id, session),
                ):
                    mine = Live(session, await session.state(), scope, opening.replacing)
                    self.live[record.id] = mine
                    self.reasons.pop(record.id, None)
                    self.stopped.discard(record.id)
                    await self._touch(record.id)
                    await self.chats.replay_input(record.id, session, opening.place)
                    started = True
                    task_status.started()
                    await self.chats.follow_beside(record.id, session, opening.place, self._follow)
                    ended = True
        except Exception as error:
            if not started:
                raise
            log.exception("session %s failed", record.id)
            failure: BaseException = error
            while isinstance(failure, BaseExceptionGroup):
                failure = failure.exceptions[0]
            reason = f"the harness failed: {failure}"
        finally:
            if mine is not None and self.live.get(record.id) is mine:
                del self.live[record.id]
        if started and not scope.cancel_called and record.id not in self.ending:
            if ended:
                self.stopped.add(record.id)
            self.reasons[record.id] = (reason, now())
            self._changed(record.id)

    async def _follow(self, id: str, session: HarnessSession) -> None:
        async for state in session.states():
            live = self.live.get(id)
            if live is None or state.activity == "ended":
                return
            if state == live.state:
                continue
            live.state = state
            await self._touch(id)
            self._changed(id)

    async def _touch(self, id: str) -> None:
        """Note that the session is active, and its conversation once the harness knows it."""
        live = self.live.get(id)
        conversation = None if live is None else await live.session.conversation()
        fields: dict[str, Any] = {"active": now()}
        if conversation is not None:
            fields["conversation"] = conversation
        with suppress(RpcError):
            await self._update(id, **fields)

    async def answered(self, id: str, model: str) -> None:
        """Keep the model that wrote the session's newest reply, as the usage counts it."""
        if id in self.records and self.records[id].answered != model:
            with suppress(RpcError):
                await self._update(id, answered=model)
            self._changed(id)

    async def _recover(self, record: SessionRecord) -> None:
        """After a restart, or when the kernel lost it: open a session again when its
        agent still runs, and note when it is known to have stopped."""
        available = self.sources.available(record)
        if isinstance(available, str):
            self.reasons[record.id] = (available, now())
            return
        harness, place = available
        if self.sources.offline(place):
            self.stopped.add(record.id)
            return
        if record.launch is None:
            self.reasons[record.id] = ("the agent never started", now())
            self.stopped.add(record.id)
            return
        try:
            if harness.capabilities.terminal and not await self._terminal_alive(record, place):
                self.reasons[record.id] = ("the agent stopped", record.active)
                self.stopped.add(record.id)
                return
            await self._open(Opening(record, harness, place))
        except PlaceError as error:
            self.reasons[record.id] = (f"the place cannot be reached: {error}", now())
        except Exception as error:  # noqa: BLE001 - a session that cannot be opened again leaves the others to be recovered
            log.warning("session %s could not be opened again: %s", record.id, error)
            self.reasons[record.id] = (f"the harness could not open it: {error}", now())

    async def _terminal_alive(self, record: SessionRecord, place: Place) -> bool:
        return any(t.name == record.terminal and t.alive for t in await place.terminals())

    def _running(self, id: str) -> Live:
        self.sources.require_place_running(self.record(id).place)
        if (live := self.live.get(id)) is None:
            raise refused("the session's agent is not running", id=id)
        return live

    async def send(
        self, id: str, text: str | Outgoing, sender: Sender = PERSON, event: str | None = None
    ) -> Sent:
        sent = await self.chats.send(id, self._running(id).session, text, sender, event)
        await self._touch(id)
        return sent

    async def stop(self, id: str) -> SessionInfo:
        live = self._running(id)
        await self.chats.stop(id, live.session, working=live.state.activity == "working")
        return self.info(id)

    async def rename(self, id: str, name: Name) -> SessionInfo:
        self.record(id)
        await self._update(id, name=name)
        self._changed(id)
        return self.info(id)

    def _unknown(self, record: SessionRecord) -> bool:
        """Whether the session's agent may run without the kernel following it."""
        known = self.live.keys() | self.starting | self.ending | self.stopped
        return record.ended is None and record.id not in known

    def _sharing(self, record: SessionRecord) -> list[SessionRecord]:
        """The other sessions in the same conversation of the same harness."""
        return [
            other
            for other in self.records.values()
            if other.id != record.id
            and record.conversation is not None
            and (other.harness, other.conversation) == (record.harness, record.conversation)
        ]

    async def _look_again(self, record: SessionRecord) -> bool:
        """Look again for the agents of the session and of those sharing its conversation
        that may run unfollowed; true when the session's own is followed again."""
        lost = self._unknown(record)
        for other in [record, *self._sharing(record)]:
            if self._unknown(other):
                await self._recover(other)
                self._changed(other.id)
        return lost and record.id in self.live

    async def resume(self, id: str) -> SessionInfo:
        """Launch the session's agent again into its conversation, or follow it again
        when it still runs."""
        self.sources.require_place_running(self.record(id).place)
        if await self._look_again(self.record(id)):
            return self.info(id)
        async with self._lock:
            record = self.record(id)
            self.sources.require_place_running(record.place)
            harness, place = self._resumable(record)
            self.starting.add(id)
        self._changed(id)
        needs = None
        try:
            snapshot = await self.kinds.started_with(record)
            choice = await self.sources.resumed(record)
            needs = await self.sources.needs(choice, record.harness, place, id)
            await self._launch(Opening(record, harness, place), snapshot, needs)
        except Exception as error:
            reason = scrub(f"the agent did not start: {error}", needs)
            self.reasons[id] = (reason, now())
            raise refused(reason, id=id) from error
        finally:
            self.starting.discard(id)
            self._changed(id)
        await self.chats.notice(id, "The agent was started again in this conversation.")
        return self.info(id)

    def _runs(self, id: str) -> bool:
        """Whether the session's agent is followed, starting or ending, and not known to
        have ended."""
        live = self.live.get(id)
        followed = live is not None and live.state.activity != "ended"
        return followed or id in self.starting or id in self.ending

    def _resumable(self, record: SessionRecord) -> tuple[Harness, Place]:
        if record.ended is not None:
            raise refused("the session has ended", id=record.id)
        if self._runs(record.id):
            raise refused("the session is running", id=record.id)
        if self._unknown(record):
            reason = self.reasons[record.id][0]
            raise refused(f"it is not known whether the agent still runs: {reason}", id=record.id)
        harness, place = self.sources.harness(record.harness), self.sources.place(record.place)
        if not harness.capabilities.resume:
            raise refused(f"{harness.name} cannot resume a conversation", id=record.id)
        if record.conversation is None:
            raise refused("the session has no conversation to resume yet", id=record.id)
        for other in self._sharing(record):
            if self._runs(other.id):
                raise refused(f"{other.name} runs this conversation", id=record.id, other=other.id)
            if self._unknown(other):
                why = self.reasons[other.id][0]
                reason = f"it is not known whether {other.name} still runs this conversation: {why}"
                raise refused(reason, id=record.id, other=other.id)
        return harness, place

    async def end(self, id: str) -> SessionInfo:
        """End the session's agent and keep its record as ended, once the end is
        confirmed; otherwise refuse with the reason and keep the record as it was."""
        async with self._lock:
            record = self.record(id)
            if record.ended is not None:
                return self.info(id)
            if id in self.starting or id in self.ending:
                raise refused("the session is starting or ending", id=id)
            self.ending.add(id)
        try:
            available = self.sources.available(record)
            if isinstance(available, str):
                raise refused(f"the agent did not end: {available}", id=id)
            harness, place = available
            following = self.live.get(id)
            await end_agent(record, harness, place, following.session if following else None)
            live = self.live.pop(id, None)
            if live is not None:
                live.scope.cancel()
            await self._update(id, ended=now(), active=now())
            await self.chats.ended(id)
            self.reasons.pop(id, None)
            await discard(place, id)
        finally:
            self.ending.discard(id)
        self._changed(id)
        return self.info(id)

    async def remove(self, id: str) -> None:
        async with self._lock:
            record = self.record(id)
            if record.ended is None:
                raise refused("only an ended session is removed", id=id)
            await self._forget_record(id)
            await self.kinds.forget(record.kind_version, self.records)
        await self.chats.remove(id)
        self.publish(REMOVED, SessionRemoved(id=id))

    async def _forget_record(self, id: str) -> None:
        records = dict(self.records)
        del records[id]
        await self._keep(records)

    def keeps(self, id: str) -> bool:
        return id in self.records or id in self._remaining.ids

    async def prune_chat_receipts(self, id: str, messages: set[str]) -> None:
        async with self._lock:
            if id in self.records:
                await self.chats.prune_receipts(id, messages)

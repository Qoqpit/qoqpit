"""Sessions: one agent, in one harness, in one place, remembered across kernel restarts.

A session's record lives in `sessions.json` of the data directory, written whole and
atomically on every change. While the kernel runs, each session whose agent runs is
open in its harness, which gives its state. The kernel adds `starting`, while it
launches the agent, `interrupted`, when its agent is known to have stopped, and
`unknown`, when it cannot tell, for a place or a harness that does not answer. A session
is resumed into its own conversation, never into one another agent runs or may run; an
unknown agent is looked for again, never launched twice nor ended for a resume. A
session is recorded as ended only once its agent's end is confirmed.

Every launch runs in a terminal of its place when the harness declares one; a harness
without a terminal is opened as it is, since places have no other way to run a program.
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import astuple, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import anyio.to_thread
from anyio.abc import TaskGroup, TaskStatus

from qoqpit.kernel import session_records
from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.harnesses import (
    HARNESSES,
    AgentState,
    Harness,
    HarnessError,
    HarnessSession,
    LaunchRequest,
    Running,
)
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.places import PLACES, Place, PlaceError, TerminalNotFoundError
from qoqpit.kernel.session_kinds import SessionKinds, kind_launch
from qoqpit.kernel.session_records import (
    Name,
    NewSession,
    SessionInfo,
    SessionRecord,
    SessionRemoved,
    SessionState,
    StoredLaunch,
    now,
    refused,
)

log = logging.getLogger(__name__)

CHANGED = "kernel.sessions.changed"
REMOVED = "kernel.sessions.removed"
END_TIME = 30
"""Seconds a harness has to end an agent that runs without a terminal."""


@dataclass
class Live:
    """A session whose agent runs, open in its harness."""

    session: HarnessSession
    state: AgentState
    scope: anyio.CancelScope


@dataclass
class Opening:
    record: SessionRecord
    harness: Harness
    place: Place


@dataclass
class Sessions:
    """Every session, kept in the data directory, or only in memory without one."""

    data: Path | None
    contributions: Contributions
    publish: Callable[[str, ApiModel], object]
    kinds: SessionKinds
    counting: Callable[[str, HarnessSession], AbstractAsyncContextManager[None]]
    records: dict[str, SessionRecord] = field(default_factory=dict)
    live: dict[str, Live] = field(default_factory=dict)
    starting: set[str] = field(default_factory=set)
    ending: set[str] = field(default_factory=set)
    stopped: set[str] = field(default_factory=set)
    """The sessions not ended whose agent is known to have stopped."""
    reasons: dict[str, tuple[str, datetime]] = field(default_factory=dict)
    """Why each session the kernel does not follow is interrupted, and since when."""
    _lock: anyio.Lock = field(default_factory=anyio.Lock)
    _tasks: TaskGroup | None = None

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Read the records, open again every session whose agent still runs, and keep
        them open until the context ends; the agents keep running after it."""
        if self.data is not None:
            self.records = await anyio.to_thread.run_sync(session_records.load, self.data)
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

    async def _save(self) -> None:
        if self.data is not None:
            with anyio.CancelScope(shield=True):
                records = dict(self.records)
                await anyio.to_thread.run_sync(session_records.save, self.data, records)

    async def _update(self, id: str, **fields: Any) -> SessionRecord:
        """Change fields of the newest record, under the lock, and keep it."""
        async with self._lock:
            record = self.records[id] = self.record(id).model_copy(update=fields)
            await self._save()
            return record

    def info(self, id: str) -> SessionInfo:
        record = self.record(id)
        state: SessionState = "interrupted" if id in self.stopped else "unknown"
        since, reason, waiting_for = record.active, None, None
        live = self.live.get(id)
        if record.ended is not None:
            state, since = "ended", record.ended
        elif id in self.starting:
            state = "starting"
        elif live is not None and live.state.activity == "ended":
            state, since, reason = "interrupted", live.state.since, "the agent ended"
        elif live is not None:
            state, since, waiting_for = astuple(live.state)
        elif id in self.reasons:
            reason, since = self.reasons[id]
        fields = record.model_dump(exclude={"launch", "ended"})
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

    def _harness(self, id: str) -> Harness:
        contribution = self.contributions.of(HARNESSES).get(id)
        if contribution is None:
            raise RpcError(INVALID_PARAMS, "Unknown harness", {"harness": id})
        return contribution.implementation

    def _place(self, id: str) -> Place:
        contribution = self.contributions.of(PLACES).get(id)
        if contribution is None:
            raise RpcError(INVALID_PARAMS, "Unknown place", {"place": id})
        return contribution.implementation

    def _available(self, record: SessionRecord) -> tuple[Harness, Place] | str:
        """The session's harness and place, or why one of them is not available."""
        harness = self.contributions.of(HARNESSES).get(record.harness)
        place = self.contributions.of(PLACES).get(record.place)
        if harness is None:
            return f"the harness {record.harness} is not available"
        if place is None:
            return f"the place {record.place} is not available"
        return harness.implementation, place.implementation

    def _default_name(self, harness: Harness) -> str:
        taken = {record.name for record in self.records.values()}
        number = 1
        while f"{harness.name} {number}" in taken:
            number += 1
        return f"{harness.name} {number}"

    async def create(self, params: NewSession) -> SessionInfo:
        snapshot = None if params.kind is None else await self.kinds.take(params.kind)
        harness_id = params.harness or (snapshot.harness if snapshot else None)
        if harness_id is None:
            raise RpcError(INVALID_PARAMS, "No harness: name one, or a kind that names one")
        harness, place = self._harness(harness_id), self._place(params.place)
        async with self._lock:
            moment = now()
            record = SessionRecord(
                id=uuid4().hex,
                name=params.name or self._default_name(harness),
                harness=harness_id,
                place=params.place,
                kind=params.kind,
                kind_version=snapshot.version if snapshot else None,
                folder=params.folder,
                created=moment,
                active=moment,
            )
            self.records[record.id] = record
            self.starting.add(record.id)
            await self._save()
        self._changed(record.id)
        try:
            request = await self.kinds.request(place, record, snapshot)
            await self._launch(Opening(record, harness, place), request)
        except Exception as error:
            for launch in (record.id, kind_launch(record.id)):
                with suppress(PlaceError):
                    await place.discard(launch)
            async with self._lock:
                del self.records[record.id]
                await self._save()
            await self.kinds.forget(record.kind_version, self.records)
            self.publish(REMOVED, SessionRemoved(id=record.id))
            raise refused(f"the agent did not start: {error}") from error
        finally:
            self.starting.discard(record.id)
        if params.message is not None:
            await self.send(record.id, params.message)
        self._changed(record.id)
        return self.info(record.id)

    async def _launch(self, opening: Opening, request: LaunchRequest) -> None:
        """Launch the agent in its place and open it; on a failure, end what started."""
        record, harness, place = opening.record, opening.harness, opening.place
        launch = await harness.launch(request, place)
        terminal = None
        if harness.capabilities.terminal:
            terminal = (await place.start(launch.terminal(record.id))).name
        try:
            fields: dict[str, Any] = {
                "launch": StoredLaunch.of(launch),
                "terminal": terminal,
                "active": now(),
            }
            if launch.conversation is not None:
                fields["conversation"] = launch.conversation
            updated = await self._update(record.id, **fields)
            await self._open(Opening(updated, harness, place))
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
        running = Running(record.id, record.launch.launch(), record.terminal)
        reason = "the agent ended"
        try:
            with anyio.CancelScope() as scope:
                async with (
                    opening.harness.open(running, opening.place) as session,
                    self.counting(record.id, session),
                ):
                    mine = Live(session, await session.state(), scope)
                    self.live[record.id] = mine
                    self.reasons.pop(record.id, None)
                    self.stopped.discard(record.id)
                    await self._touch(record.id)
                    started = True
                    task_status.started()
                    await self._follow(record.id, session)
                    ended = True
        except Exception as error:
            if not started:
                raise
            log.exception("session %s failed", record.id)
            reason = f"the harness failed: {error}"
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

    async def _recover(self, record: SessionRecord) -> None:
        """After a restart, or when the kernel lost it: open a session again when its
        agent still runs, and note when it is known to have stopped."""
        available = self._available(record)
        if isinstance(available, str):
            self.reasons[record.id] = (available, now())
            return
        harness, place = available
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

    async def send(self, id: str, text: str) -> None:
        live = self.live.get(id)
        if live is None:
            raise refused("the session's agent is not running", id=id)
        try:
            await live.session.send(text)
        except HarnessError as error:
            raise refused(f"the agent took no message: {error}", id=id) from error
        await self._touch(id)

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
        if await self._look_again(self.record(id)):
            return self.info(id)
        async with self._lock:
            record = self.record(id)
            harness, place = self._resumable(record)
            self.starting.add(id)
        self._changed(id)
        try:
            snapshot = await self.kinds.started_with(record)
            request = await self.kinds.request(place, record, snapshot, record.conversation)
            if record.terminal is not None:
                with suppress(TerminalNotFoundError):
                    await place.end(record.terminal)
            await self._launch(Opening(record, harness, place), request)
        except Exception as error:
            self.reasons[id] = (f"the agent did not start: {error}", now())
            raise refused(f"the agent did not start: {error}", id=id) from error
        finally:
            self.starting.discard(id)
            self._changed(id)
        return self.info(id)

    def _resumable(self, record: SessionRecord) -> tuple[Harness, Place]:
        if record.ended is not None:
            raise refused("the session has ended", id=record.id)
        if record.id in self.live or record.id in self.starting or record.id in self.ending:
            raise refused("the session is running", id=record.id)
        if self._unknown(record):
            reason = self.reasons[record.id][0]
            raise refused(f"it is not known whether the agent still runs: {reason}", id=record.id)
        harness, place = self._harness(record.harness), self._place(record.place)
        if not harness.capabilities.resume:
            raise refused(f"{harness.name} cannot resume a conversation", id=record.id)
        if record.conversation is None:
            raise refused("the session has no conversation to resume yet", id=record.id)
        for other in self._sharing(record):
            if {other.id} & (self.live.keys() | self.starting | self.ending):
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
            place = await self._end_agent(record)
            live = self.live.pop(id, None)
            if live is not None:
                live.scope.cancel()
            await self._update(id, ended=now(), active=now())
            self.reasons.pop(id, None)
            for launch in (id, kind_launch(id)):
                try:
                    await place.discard(launch)
                except PlaceError as error:
                    log.warning("the files of session %s were left in its place: %s", id, error)
        finally:
            self.ending.discard(id)
        self._changed(id)
        return self.info(id)

    async def _end_agent(self, record: SessionRecord) -> Place:
        """End the agent and return once that is confirmed: its terminal is gone, or its
        harness, followed now or opened again for it, has ended it."""
        available = self._available(record)
        if isinstance(available, str):
            raise refused(f"the agent did not end: {available}", id=record.id)
        harness, place = available
        try:
            if record.terminal is not None:
                with suppress(TerminalNotFoundError):
                    await place.end(record.terminal)
            elif record.launch is not None:
                await self._end_without_terminal(record.id, record.launch, harness, place)
        except Exception as error:
            raise refused(f"the agent did not end: {error}", id=record.id) from error
        return place

    async def _end_without_terminal(
        self, id: str, launch: StoredLaunch, harness: Harness, place: Place
    ) -> None:
        live = self.live.get(id)
        with anyio.fail_after(END_TIME):
            if live is not None:
                await live.session.end()
                return
            running = Running(id, launch.launch(), None)
            async with harness.open(running, place) as session:
                await session.end()

    async def remove(self, id: str) -> None:
        async with self._lock:
            record = self.record(id)
            if record.ended is None:
                raise refused("only an ended session is removed", id=id)
            del self.records[id]
            await self._save()
        await self.kinds.forget(record.kind_version, self.records)
        self.publish(REMOVED, SessionRemoved(id=id))

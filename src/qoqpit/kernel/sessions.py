"""Sessions and their durable records, supervised while the kernel runs."""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import astuple, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
from anyio.abc import TaskGroup, TaskStatus

from qoqpit.kernel import session_records, session_start, worktrees
from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.chat_records import PERSON, Sender, Sent
from qoqpit.kernel.chats import Chats, Outgoing
from qoqpit.kernel.copies import Copies
from qoqpit.kernel.data import DataWriter, KeptFiles
from qoqpit.kernel.harnesses import Harness, HarnessSession, Running, SourceLaunch
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.place_lifecycle import OFFLINE, machine_state
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.record_files import Remainder
from qoqpit.kernel.session_end import (
    discard,
    end_agent,
    end_workspace,
    remove_terminal,
    terminal_alive,
)
from qoqpit.kernel.session_isolation import in_proot, isolation_home, require_proot
from qoqpit.kernel.session_kinds import KindSnapshot, SessionKinds
from qoqpit.kernel.session_naming import Naming
from qoqpit.kernel.session_placement import launch_worker, release, session_worker, worktree_host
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
)
from qoqpit.kernel.session_resume import Resumes
from qoqpit.kernel.session_sources import SessionSources, scrub
from qoqpit.kernel.session_switch import Switches
from qoqpit.kernel.side_chats import SideChats
from qoqpit.kernel.terminal_launch import mark_launch
from qoqpit.kernel.terminals import Terminals

log = logging.getLogger(__name__)

CHANGED = "kernel.sessions.changed"
REMOVED = "kernel.sessions.removed"
STARTED_AGAIN = "The agent was started again in this conversation."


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
    resumes: Resumes = field(init=False)
    naming: Naming = field(init=False)
    record_lock: anyio.Lock = field(default_factory=anyio.Lock)
    switches: Switches = field(init=False)
    copies: Copies = field(init=False)
    side_chats: SideChats = field(init=False)
    _tasks: TaskGroup | None = None

    def __post_init__(self) -> None:
        self.chats = Chats(self.data, self.publish, self.writer)
        self.resumes = Resumes(self)
        self.naming = Naming(self)
        self.switches = Switches(self)
        self.copies = Copies(lambda: self.records)
        self.side_chats = SideChats(self)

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
            self.resumes.recovered()
            try:
                yield
            finally:
                self._tasks = None
                tasks.cancel_scope.cancel()

    async def open_session(self, opening: "Opening") -> "Live":
        """Open a session's agent in its harness; returns the live record."""
        raise NotImplementedError("recovery open_session")  # placeholder

    async def keep_records(self, records: dict[str, SessionRecord]) -> None:
        if (data := self.data) is None:
            self.records = records
            return

        def save(files: KeptFiles) -> None:
            session_records.save(data, records, self._remaining, files)

        def accept(_: None) -> None:
            self.records = records

        await self.writer.commit(save, accept=accept)

    async def update(self, id: str, **fields: Any) -> SessionRecord:
        """Change fields of the newest record, under the lock, and keep it."""
        async with self.record_lock:
            record = self.record(id).model_copy(update=fields)
            await self.keep_records({**self.records, id: record})
            return record

    def info(self, id: str) -> SessionInfo:
        record = self.record(id)
        state: SessionState = "interrupted" if id in self.stopped else "unknown"
        since, reason, waiting_for, question = record.active, None, None, None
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
            state, since, waiting_for, reason = astuple(live.state)[:4]
            question = live.state.question
        elif id in self.reasons:
            reason, since = self.reasons[id]
        info = session_records.session_info(record, state, since, waiting_for, reason)
        return self.resumes.shown(record, session_records.asking(info, question))

    def record(self, id: str) -> SessionRecord:
        record = self.records.get(id)
        if record is None:
            raise RpcError(INVALID_PARAMS, "Unknown session", {"id": id})
        return record

    def changed(self, id: str) -> None:
        if (record := self.records.get(id)) is None:
            return
        self.publish(CHANGED, self.info(id))
        for other in self.resumes.waiting_on(record):
            self.publish(CHANGED, self.info(other.id))

    async def create(self, params: NewSession) -> SessionInfo:
        return await session_start.create(self, params)

    async def launch(
        self, opening: Opening, snapshot: KindSnapshot | None, source: SourceLaunch | None
    ) -> None:
        record, harness, place = opening.record, opening.harness, opening.place
        home = await isolation_home(place, record) if record.run_in_proot else None
        if record.launch is not None:
            await self.sources.histories.prepare_resume(record, harness, place)
        login = await self.sources.login_for(record, harness, place)
        request, environment, instructions = await self.kinds.request(place, record, snapshot)
        if record.conversation is not None and record.terminal is not None:
            await remove_terminal(place, record.terminal)
        launch = await harness.launch(replace(request, source=source), place)
        launch = replace(launch, environment={**launch.environment, **environment})
        terminal = None
        if secret := () if source is None else source.secrets.keys():
            self.sources.allow_secrets(place)
        try:
            if harness.capabilities.terminal:
                spec = launch.terminal(record.id, secret=secret)
                if home is not None:
                    spec = in_proot(spec, home)
                with anyio.CancelScope(shield=True):
                    spec = await mark_launch(self, record, place, spec)
                    terminal = (await self.terminals.start_in(place, spec, login)).name
            fields: dict[str, Any] = {
                "launch": StoredLaunch.of(launch, secret, record.launch),
                "command_instructions": instructions,
                "proot_home": home,
                "terminal": terminal,
                "pending_terminal": None,
                "active": now(),
            }
            if launch.conversation is not None:
                fields["conversation"] = launch.conversation
            updated = await self.update(record.id, **fields)
            await self._open(
                replace(opening, record=updated, launch=launch, replacing=record.launch is not None)
            )
        except BaseException:
            if terminal is not None:
                with anyio.CancelScope(shield=True):
                    try:
                        await place.end(terminal)
                    except PlaceError:
                        self.stopped.discard(record.id)
            raise

    def tasks(self) -> TaskGroup:
        if self._tasks is None:
            raise RuntimeError("sessions are opened only while the kernel runs")
        return self._tasks

    async def _open(self, opening: Opening) -> None:
        await self.tasks().start(self._watch, opening)

    async def _watch(self, opening: Opening, *, task_status: TaskStatus[None]) -> None:
        """Keep a session open, following its state, until its agent ends."""
        record, started, mine, ended = opening.record, False, None, False
        if record.launch is None:
            raise RuntimeError(f"session {record.id} was never launched")
        terminal = record.terminal
        order = (
            self.terminals.input_orders.for_terminal(record.place, terminal) if terminal else None
        )
        running = Running(
            record.id,
            opening.launch or record.launch.launch(),
            terminal,
            order,
            trust_workspace=opening.trust_workspace,
        )
        reason = "the agent ended"
        try:
            with anyio.CancelScope() as scope:
                async with (
                    opening.harness.open(running, opening.place) as session,
                    self.counting(record.id, session),
                ):
                    if opening.notice is not None:
                        await self.chats.notice(record.id, opening.notice)
                    mine = Live(
                        session, await session.state(), scope, opening.replacing, opening.place
                    )
                    self.live[record.id] = mine
                    self.reasons.pop(record.id, None)
                    self.stopped.discard(record.id)
                    await self._touch(record.id)
                    await self.resumes.opened(record, mine.state)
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
            self.changed(record.id)
            if ended:
                await self.resumes.ended(record.id, mine.state if mine else None)

    async def _follow(self, id: str, session: HarnessSession) -> None:
        async for state in session.states():
            live = self.live.get(id)
            if live is None or state.activity == "ended":
                return
            if state == live.state:
                continue
            live.state = state
            await self._touch(id)
            self.changed(id)
            self.naming.turned(id, state)

    async def _touch(self, id: str) -> None:
        """Note that the session is active, and its conversation once the harness knows it."""
        live = self.live.get(id)
        conversation = None if live is None else await live.session.conversation()
        fields: dict[str, Any] = {"active": now()}
        if conversation is not None:
            fields["conversation"] = conversation
        with suppress(RpcError):
            await self.update(id, **fields)

    async def answered(self, id: str, model: str, effort: str | None) -> None:
        """Keep the model that wrote the session's newest reply, and its effort, as the
        usage counts them."""
        record = self.records.get(id)
        if record is not None and (record.answered, record.effort) != (model, effort):
            with suppress(RpcError):
                await self.update(id, answered=model, effort=effort)
            self.changed(id)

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
            reason = session_records.START_UNCERTAIN
            if record.start_operation is None or record.start_operation.finished:
                reason = "the agent never started"
                self.stopped.add(record.id)
            self.reasons[record.id] = (reason, now())
            return
        try:
            worker = await session_worker(self, place, record)
            if worker is None or (
                harness.capabilities.terminal and not await terminal_alive(record, worker)
            ):
                self.reasons[record.id] = ("the agent stopped", record.active)
                self.stopped.add(record.id)
                return
            await self._open(Opening(record, harness, worker))
        except PlaceError as error:
            self.reasons[record.id] = (f"the place cannot be reached: {error}", now())
        except Exception as error:  # noqa: BLE001 - a session that cannot be opened again leaves the others to be recovered
            log.warning("session %s could not be opened again: %s", record.id, error)
            self.reasons[record.id] = (f"the harness could not open it: {error}", now())

    def _running(self, id: str) -> Live:
        self.sources.require_place_running(self.record(id).place)
        if (live := self.live.get(id)) is None:
            raise refused("the session's agent is not running", id=id)
        return live

    async def send(
        self, id: str, text: str | Outgoing, sender: Sender = PERSON, event: str | None = None
    ) -> Sent:
        if isinstance(text, Outgoing) and text.operation_key is not None:
            self.record(id)
            if previous := await self.chats.retried(id, text):
                return previous
        sent = await self.chats.send(id, self._running(id).session, text, sender, event)
        await self._touch(id)
        return sent

    async def stop(self, id: str) -> SessionInfo:
        live = self._running(id)
        await self.chats.stop(id, live.session, working=live.state.activity == "working")
        return self.info(id)

    async def rename(self, id: str, name: Name) -> SessionInfo:
        self.record(id)
        await self.update(id, name=name, named_by="person")
        self.changed(id)
        return self.info(id)

    def unknown(self, record: SessionRecord) -> bool:
        """Whether the session's agent may run without the kernel following it."""
        known = self.live.keys() | self.starting | self.ending | self.stopped
        return record.ended is None and record.id not in known

    async def _look_again(self, record: SessionRecord) -> bool:
        """Look again for the agents of the session and of those sharing its conversation
        that may run unfollowed; true when the session's own is followed again."""
        lost = self.unknown(record)
        for other in [record, *session_records.sharing(record, self.records.values())]:
            if self.unknown(other):
                await self._recover(other)
                self.changed(other.id)
        return lost and record.id in self.live

    async def resume(self, id: str) -> SessionInfo:
        """Launch the session's agent again into its conversation, or follow it again
        when it still runs."""
        self.sources.require_place_running(self.record(id).place)
        if await self._look_again(self.record(id)):
            return self.info(id)
        async with self.record_lock:
            record = self.record(id)
            self.sources.require_place_running(record.place)
            harness, place = self._resumable(record)
            self.starting.add(id)
        self.changed(id)
        needs = None
        try:
            if record.run_in_proot:
                await require_proot(place, harness)
            await worktrees.check_resume(worktree_host(place), record.worktree, record.conversation)
            worker = await launch_worker(self, place, record)
            snapshot = await self.kinds.started_with(record)
            choice = await self.sources.resumed(record)
            needs = await self.sources.needs(choice, record.harness, worker, id)
            opening = Opening(record, harness, worker, notice=STARTED_AGAIN)
            await self.launch(opening, snapshot, needs)
        except Exception as error:
            reason = scrub(f"the agent did not start: {error}", needs)
            self.reasons[id] = (reason, now())
            await self.resumes.failed(id)
            raise refused(reason, id=id) from error
        finally:
            self.starting.discard(id)
            self.changed(id)
        return self.info(id)

    def runs(self, id: str) -> bool:
        """Whether the session's agent is followed, starting or ending, and not known to
        have ended."""
        live = self.live.get(id)
        followed = live is not None and live.state.activity != "ended"
        return followed or id in self.starting or id in self.ending

    def _resumable(self, record: SessionRecord) -> tuple[Harness, Place]:
        self.resumes.require(record)
        return self.sources.harness(record.harness), self.sources.place(record.place)

    async def end(self, id: str) -> SessionInfo:
        """End the session's agent and keep its record as ended, once the end is
        confirmed; otherwise refuse with the reason and keep the record as it was."""
        async with self.record_lock:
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
            worker = await session_worker(self, place, record)
            await end_agent(record, harness, worker, following.session if following else None)
            live = self.live.pop(id, None)
            if live is not None:
                live.scope.cancel()
            if worker is not None and place is not worker:
                await discard(worker, record)
            await release(self, place, record)
            await self.update(id, ended=now(), active=now(), pending_terminal=None)
            if record.worktree is not None:
                tree = await end_workspace(
                    worktree_host(place), record.worktree, record, self.records.values()
                )
                await self.update(id, worktree=tree)
            await self.chats.ended(id)
            self.reasons.pop(id, None)
            if place is worker:
                await discard(place, record)
        except PlaceError as error:
            raise refused(f"the session could not be ended: {error}", id=id) from error
        finally:
            self.ending.discard(id)
        self.changed(id)
        return self.info(id)

    async def remove(self, id: str) -> None:
        async with self.record_lock:
            record = self.record(id)
            if record.ended is None:
                raise refused("only an ended session is removed", id=id)
            await self.forget_record(id)
            await self.kinds.forget(record.kind_version, self.records)
        await self.chats.remove(id)
        self.removed(id)

    def removed(self, id: str) -> None:
        self.publish(REMOVED, SessionRemoved(id=id))

    async def forget_record(self, id: str) -> None:
        records = dict(self.records)
        del records[id]
        await self.keep_records(records)

    def keeps(self, id: str) -> bool:
        return id in self.records or id in self._remaining.ids

    async def prune_chat_receipts(self, id: str, messages: set[str]) -> None:
        async with self.record_lock:
            if id in self.records:
                await self.chats.prune_receipts(id, messages)

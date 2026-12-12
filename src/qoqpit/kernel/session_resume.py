"""Whether an interrupted session can be resumed, and resuming by themselves the sessions
whose agents ran when the kernel or their place stopped.

A record's `was_running` says that its agent ran when the kernel last knew it. It is set
once the agent is followed, and cleared when the kernel sees the agent end by itself in a
running place, or when a resume fails. A session still marked so whose agent is found
stopped after the kernel or its machine starts again is resumed once, while the setting
`kernel.sessions.autoResume` is on. A sleeping session (`session_sleep.py`) is not: only
its wake starts its agent again.
"""

import logging
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

import anyio

from qoqpit.kernel import session_records, worktrees
from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.full_folders import full_record
from qoqpit.kernel.harnesses import AgentState, HarnessError
from qoqpit.kernel.place_lifecycle import machine_state
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_placement import worktree_host
from qoqpit.kernel.session_records import SessionInfo, SessionRecord, asleep, refused
from qoqpit.kernel.settings import Setting

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

CHECK_TIME = 10
REACH_TIME = 60
REACH_POLL = 2
AUTO_RESUME = Setting(
    name="sessions.autoResume",
    value_type=bool,
    default=True,
    label="Resume interrupted sessions",
    description="After Qoqpit or a session's computer starts again, start the sessions "
    "that were running there again, each once, in their own conversations.",
    order=23,
    section="Sessions",
)

Refusal = tuple[str, dict[str, str]]
"""Why a session is not resumed now, with the data its refusal names."""


async def folder_present(place: Place, folder: str) -> None:
    try:
        await place.run(["true"], CHECK_TIME, folder)
    except FileNotFoundError as error:
        raise ValueError(f"the folder {folder} is gone") from error


@dataclass
class Resumes:
    sessions: "Sessions"
    checked: dict[str, tuple[datetime, str | None]] = field(default_factory=dict)
    """By session: the moment of the interruption last checked, and what was found gone."""
    checking: set[str] = field(default_factory=set)
    resuming: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.setting = self.sessions.sources.settings.declare("kernel", AUTO_RESUME)

    def blocked(self, record: SessionRecord) -> Refusal | None:
        """Why the session cannot be resumed now, as far as the kernel knows without asking
        its place."""
        return self.state(record) or self.means(record) or self.shared(record)

    def state(self, record: SessionRecord) -> Refusal | None:
        sessions, id = self.sessions, record.id
        if record.ended is not None:
            return "the session has ended", {}
        if sessions.runs(id):
            return "the session is running", {}
        if sessions.unknown(record):
            why = sessions.reasons.get(id, ("not looked for yet",))[0]
            return f"it is not known whether the agent still runs: {why}", {}
        return None

    def means(self, record: SessionRecord, *, unused: bool = False) -> Refusal | None:
        """What a resume of the record lacks. An `unused` or sleeping session without a
        conversation lacks none: only such a one sleeps without it, and it starts fresh."""
        available = self.sessions.sources.available(record)
        if isinstance(available, str):
            return available, {}
        harness, place = available
        machine = machine_state(self.sessions.contributions, place.id)
        if not harness.capabilities.resume:
            reason = f"{harness.name} cannot resume a conversation"
        elif record.conversation is None and not (unused or asleep(record)):
            reason = "the session has no conversation to resume yet"
        elif machine is not None and machine.phase != "running":
            reason = f"the machine is {machine.phase}"
        else:
            return None
        return reason, {}

    def shared(self, record: SessionRecord) -> Refusal | None:
        for other in session_records.sharing(record, self.sessions.records.values()):
            if self.sessions.runs(other.id):
                return f"{other.name} runs this conversation", {"other": other.id}
            if self.sessions.unknown(other):
                why = self.sessions.reasons.get(other.id, ("not looked for yet",))[0]
                reason = f"it is not known whether {other.name} still runs this conversation: {why}"
                return reason, {"other": other.id}
        return None

    def waiting_on(self, record: SessionRecord) -> list[SessionRecord]:
        """The interrupted sessions in the record's conversation, whose Resume turns on
        whether its agent runs."""
        sessions = self.sessions
        waiting = sessions.stopped - sessions.live.keys()
        return [
            other
            for other in session_records.sharing(record, sessions.records.values())
            if other.ended is None and other.id in waiting
        ]

    def require(self, record: SessionRecord) -> None:
        if (refusal := self.blocked(record)) is not None:
            reason, data = refusal
            raise refused(reason, id=record.id, **data)

    def shown(self, record: SessionRecord, info: SessionInfo) -> SessionInfo:
        """The session as the API shows it, with why it cannot be resumed, or woken, when
        interrupted or sleeping."""
        if info.state not in ("interrupted", "sleeping"):
            return info
        if (reason := self.refusal(record, info.since)) is None:
            return info
        return info.model_copy(update={"resume_refused": reason})

    def refusal(self, record: SessionRecord, since: datetime) -> str | None:
        """Why the interrupted session cannot be resumed: what the kernel knows, else what
        its place said when the interruption that began at `since` was checked, which is
        asked for when it was not."""
        if (refusal := self.blocked(record)) is not None:
            return refusal[0]
        found = self.checked.get(record.id)
        if found is not None and found[0] == since:
            return found[1]
        if record.id not in self.checking:
            with suppress(RuntimeError):
                self.sessions.tasks().start_soon(self._check, record.id, since)
                self.checking.add(record.id)
        return None

    async def _check(self, id: str, since: datetime) -> None:
        try:
            gone = await self.gone(self.sessions.record(id))
        except RpcError:
            return
        finally:
            self.checking.discard(id)
        self.checked[id] = since, gone
        if gone is not None:
            self.sessions.changed(id)

    async def gone(self, record: SessionRecord) -> str | None:
        """What a resume needs that is gone: the model source, the folder, or the harness's
        login, as the session's place tells it."""
        available = self.sessions.sources.available(record)
        if isinstance(available, str):
            return available
        harness, place = available
        try:
            await self.sessions.sources.resumed(record)
            if record.worktree is not None:
                host = worktree_host(place)
                await worktrees.check_resume(host, record.worktree, record.conversation)
            elif not isinstance(place, ContainerPlace):
                await folder_present(place, await self.full(record))
                await self.sessions.sources.login_for(record, harness, place)
        except (ValueError, OSError, PlaceError, worktrees.WorktreeError, HarnessError) as error:
            return str(error)
        return None

    async def full(self, record: SessionRecord) -> str:
        """The session's folder as its full path, kept so; why not, as a `ValueError`."""
        try:
            return (await full_record(self.sessions, record.id)).folder
        except RpcError as error:
            raise ValueError(str((error.data or {}).get("reason") or error.message)) from error

    def forget(self, place: str) -> None:
        """Check the sessions of a place again, once it changed."""
        for record in self.sessions.records.values():
            if record.place == place:
                self.checked.pop(record.id, None)

    async def opened(self, record: SessionRecord, state: AgentState) -> None:
        """Note that the session's agent runs, once it is followed, that a session that
        slept is awake, and that a switch of its agent that failed is over once an agent
        runs in it again (one found already ended leaves it)."""
        fields: dict[str, object] = {"sleep": None} if asleep(record) else {}
        failed = record.switch is not None and record.switch.state == "failed"
        if state.activity != "ended" and failed:
            fields["switch"] = None
        if state.activity != "ended" and not record.was_running:
            fields["was_running"] = True
        if fields:
            with suppress(RpcError):
                await self.sessions.update(record.id, **fields)

    async def ended(self, id: str, state: AgentState | None) -> None:
        """The followed agent ended. One already ended when it was opened again stopped
        while the kernel did not follow it; one seen ending in a running place stopped by
        itself, and is left alone."""
        record = self.sessions.records.get(id)
        if record is None or state is None:
            return
        if state.activity == "ended":
            self.resume_soon(record)
            return
        machine = machine_state(self.sessions.contributions, record.place)
        if machine is None or machine.phase == "running":
            await self.failed(id)

    async def failed(self, id: str) -> None:
        with suppress(RpcError):
            await self.sessions.update(id, was_running=False)

    def recovered(self) -> None:
        """After the kernel opened its sessions again: resume those found stopped."""
        for record in list(self.sessions.records.values()):
            if record.id in self.sessions.stopped:
                self.resume_soon(record)

    def place_started(self, place: str) -> None:
        """After a place's machine runs again: resume its sessions that ran when it stopped."""
        self.forget(place)
        for record in list(self.sessions.records.values()):
            if record.place == place and record.id in self.sessions.stopped:
                self.resume_soon(record)

    @staticmethod
    async def reachable(place: Place) -> None:
        """Wait a while for a place that has just started to take connections."""
        with anyio.move_on_after(REACH_TIME):
            while True:
                with suppress(PlaceError):
                    if (await place.state()).reachable:
                        return
                await anyio.sleep(REACH_POLL)

    def resume_soon(self, record: SessionRecord) -> None:
        sessions = self.sessions
        if (
            record.ended is not None
            or not record.was_running
            or asleep(record)
            or record.id in self.resuming
            or not sessions.sources.settings.value(self.setting)
            or self.blocked(record) is not None
        ):
            return
        with suppress(RuntimeError):
            sessions.tasks().start_soon(self._resume, record.id)
            self.resuming.add(record.id)

    async def _resume(self, id: str) -> None:
        try:
            await self.reachable(self.sessions.sources.place(self.sessions.record(id).place))
            await self.sessions.resume(id)
        except RpcError as error:
            log.info("session %s was not resumed by itself: %s", id, error.data or error)
        finally:
            self.resuming.discard(id)

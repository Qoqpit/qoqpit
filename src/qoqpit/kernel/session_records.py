"""What is kept of a session, in `sessions.json` of the data directory, and how the
API shows it."""

import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

import anyio
from pydantic import ConfigDict, Field, StringConstraints

from qoqpit.kernel import worktrees
from qoqpit.kernel.answer_lengths import AnswerLength
from qoqpit.kernel.api.table import REFUSED, ApiModel, RpcError
from qoqpit.kernel.copy_records import Forked, ForkOf, SideOf
from qoqpit.kernel.data import KeptFiles
from qoqpit.kernel.harness_context import ContextSize
from qoqpit.kernel.harness_side_work import SessionWork
from qoqpit.kernel.harnesses import AgentState, Harness, HarnessSession, Launch, WaitingFor
from qoqpit.kernel.model_sources import OWN_LOGIN
from qoqpit.kernel.operation_keys import OperationKey, StartOperation, fingerprint
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.prices import REGION, VERSION
from qoqpit.kernel.questions import AgentQuestion, Question
from qoqpit.kernel.record_files import Record, Remainder, load_records, save_records
from qoqpit.kernel.wake_records import Wake, WakeInfo, shown
from qoqpit.kernel.worktrees import Worktree

SESSIONS_FILE = "sessions.json"
START_UNCERTAIN = "the result of starting the session is uncertain"

SessionState = Literal[
    "starting", "working", "idle", "waiting", "interrupted", "unknown", "sleeping", "ended"
]
NamedBy = Literal["person", "qoqpit", "conversation"]
"""Who gave a session its name: the person, at the start or by renaming it; Qoqpit, which
numbered it at the start; or Qoqpit from the conversation's first exchange."""
Name = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[^\n]*\S[^\n]*$")]
"""A session's name: one line of at most 200 characters, not only spaces."""


def now() -> datetime:
    return datetime.now(UTC)


class Sleep(ApiModel):
    """A session's sleep: asked for and pending until its agent's current work has ended,
    then sleeping, its agent ended and its conversation kept for a wake, which starts the
    agent again in it."""

    state: Literal["pending", "sleeping"]
    by: Literal["person", "idle"]
    """Who put it to sleep: the person, or the kernel once the session sat idle."""
    asked: datetime
    since: datetime | None = None
    """When it fell asleep; None while pending."""
    idle: int | None = None
    """The minutes the session had been idle when the kernel put it to sleep."""


def asleep(record: "SessionRecord") -> bool:
    """Whether the session sleeps: its agent ended for a sleep and has not been woken."""
    return record.sleep is not None and record.sleep.state == "sleeping"


def refused(reason: str, **data: str) -> RpcError:
    """A refusal in the session's current state, with the reason."""
    return RpcError(REFUSED, "Refused", {"reason": reason, **data})


def default_name(label: str, taken: Collection[str]) -> str:
    number = 1
    while f"{label} {number}" in taken:
        number += 1
    return f"{label} {number}"


class StoredLaunch(ApiModel):
    command: list[str]
    folder: str
    environment: dict[str, str] = Field(default_factory=dict)
    conversation: str | None = None

    @classmethod
    def of(
        cls, launch: Launch, secret: Collection[str] = (), previous: "StoredLaunch | None" = None
    ) -> "StoredLaunch":
        """What is kept of `launch`: all of it but the environment variables `secret`."""
        newer = previous.model_extra if previous is not None else None
        fields = {
            **(newer or {}),
            "command": list(launch.command),
            "folder": launch.folder,
            "environment": {k: v for k, v in launch.environment.items() if k not in secret},
            "conversation": launch.conversation,
        }
        return cls.model_validate(fields, extra="allow")

    def launch(self) -> Launch:
        return Launch(self.command, self.folder, self.environment, self.conversation)


class SwitchInfo(ApiModel):
    """A switch of a session's agent to another harness (`kernel.sessions.switch`): its
    earlier agent ending, the new one starting in a new conversation, or failed, the
    session left with its earlier agent until it is resumed or switched again."""

    harness: str
    """The harness switched to."""
    name: str
    """Its name, as it was when the switch was asked for."""
    previous: str
    """The harness switched from."""
    previous_name: str
    state: Literal["ending", "starting", "failed"]
    asked: datetime
    reason: str | None = None
    """Why it failed, in words safe to show the person."""


class AgentRun(ApiModel):
    """What a session runs its agent with, which a switch replaces and puts back when it
    fails."""

    harness: str
    source: str
    model: str | None
    resolved_model: str | None
    answered: str | None
    effort: str | None
    asked_effort: str | None
    permission_mode: str | None
    compact: str | None
    conversation: str | None
    terminal: str | None
    launch: StoredLaunch | None
    command_instructions: str | None
    context: ContextSize | None


class Switch(SwitchInfo):
    """What is kept of a switch while it runs, and once it failed."""

    id: str
    earlier: AgentRun | None = None
    """While the new agent starts: what the session ran with before, put back on failure."""
    pointer: str | None = None
    """The words that point the new agent at the earlier conversation, added to the
    instructions of its new conversation."""

    @property
    def key(self) -> str:
        """The key of its notice in the chat, which says which agent took over."""
        return f"switched-{self.id}"

    def shown(self) -> SwitchInfo:
        return SwitchInfo.model_validate(self.model_dump(include=set(SwitchInfo.model_fields)))


class TerminalProcess(ApiModel):
    pid: int = Field(gt=1)
    boot: str = Field(pattern=r"^[a-f0-9-]{36}$")
    started: str = Field(pattern=r"^[0-9]+$")


class PendingTerminal(ApiModel):
    model_config = ConfigDict(extra="allow")

    owner: str = Field(pattern=r"^[a-f0-9]{32}$")
    witness: str | None = None


class SessionRecord(Record):
    """What is kept of a session."""

    name: str
    harness: str
    place: str
    kind: str | None = None
    kind_version: str | None = None
    """The version of the kind's instructions the session started with; None in a
    record kept before versions were."""
    command_instructions: str | None = None
    """The guidance for installed commands that was appended at creation."""
    folder: str
    source: str = OWN_LOGIN
    """The model source the session was created with, and is resumed with."""
    model: str | None = None
    """The model asked for; None for the harness's own default."""
    answered: str | None = None
    """The model that wrote the newest reply; None before the first."""
    effort: str | None = None
    """The reasoning effort of the newest reply, as its harness records it; before the
    first reply the one it started with, and None where neither is known."""
    asked_effort: str | None = None
    """The effort the session starts with, and is resumed with; None for the harness's own."""
    permission_mode: str | None = None
    """The permission mode it starts with; None for the harness's own."""
    compact: str | None = None
    """The auto-compact size it starts with; None for the harness's own."""
    conversation: str | None = None
    """The harness's id of the session's conversation, once known."""
    terminal: str | None = None
    launch: StoredLaunch | None = None
    """What was last run, to open the session again after a restart."""
    created: datetime
    active: datetime
    """When the session last changed or was given a message."""
    ended: datetime | None = None
    worktree: Worktree | None = None
    run_in_proot: bool = False
    proot_home: str | None = None
    start_operation: StartOperation | None = None
    pending_terminal: PendingTerminal | None = None
    resolved_model: str | None = None
    """The model the replies name for `model`, when its harness said it differs."""
    was_running: bool = False
    """Whether its agent ran when the kernel last knew it; such a session found stopped
    after the kernel or its machine starts again is resumed by itself."""
    named_by: NamedBy = "person"
    name_asked: bool = False
    """Whether a name was asked for from the first exchange; it is asked for once."""
    context: ContextSize | None = None
    """How full the conversation is, as its harness last said; None where it cannot say."""
    wake: Wake | None = None
    """The wake its agent set (`wakes.py`), for the conversation it names."""
    sleep: Sleep | None = None
    """Its sleep, asked for or begun; None while it is awake with none asked for."""
    answer_length: AnswerLength | None = None
    """The length its typed messages ask for (`answer_lengths.py`); None for the default."""
    attachments: list[str] = Field(default_factory=list)
    """The files attached to its messages, each in a launch folder of its own on its place
    (`attachments.py`), removed when it ends."""
    side: SideOf | None = Field(default=None, exclude_if=lambda value: value is None)
    """For a side chat, whose session it is beside; None for a session."""
    switch: Switch | None = Field(default=None, exclude_if=lambda value: value is None)
    """A switch of its agent under way, or the last one, which failed (`session_switch.py`)."""
    fork: ForkOf | None = Field(default=None, exclude_if=lambda value: value is None)
    """For a fork, the session it was forked from; None for one started anew."""

    def run(self) -> AgentRun:
        """What it runs its agent with now."""
        return AgentRun.model_validate(self.model_dump(include=set(AgentRun.model_fields)))


def repeated_start(
    records: Collection[SessionRecord], operation: StartOperation | None, starting: set[str]
) -> str | None:
    if operation is None:
        return None
    for record in records:
        previous = record.start_operation
        if previous is None or previous.key != operation.key:
            continue
        if previous.intent != operation.intent:
            raise refused("the operation key was already used with different input", id=record.id)
        if not previous.finished and record.id not in starting and record.ended is None:
            raise refused(
                START_UNCERTAIN,
                id=record.id,
                operation="uncertain",
            )
        return record.id
    return None


def sharing(record: SessionRecord, records: Collection[SessionRecord]) -> list[SessionRecord]:
    """The other sessions in the same conversation of the same harness."""
    return [
        other
        for other in records
        if other.id != record.id
        and record.conversation is not None
        and (other.harness, other.conversation) == (record.harness, record.conversation)
    ]


@dataclass
class Opening:
    record: SessionRecord
    harness: Harness
    place: Place
    launch: Launch | None = None
    """What was launched, secrets too; without it, what the record keeps of it."""
    replacing: bool = False
    trust_workspace: bool = False
    notice: str | None = None
    """Written to the chat once the agent is open, before its state is shown and before a
    waiting message is given to it."""
    notice_key: str | None = None
    """Makes the notice one: written again with the same key, it is not added twice."""


@dataclass
class Live:
    """A session whose agent runs, open in its harness."""

    session: HarnessSession
    state: AgentState
    scope: anyio.CancelScope
    replacing: bool = False
    """A newly launched replacement waits for the Broker to reconcile its old offers."""
    place: Place | None = None
    work: SessionWork | None = None
    """What its agent does beside its answers, as its harness last read it (`side_work.py`)."""


class SessionInfo(ApiModel):
    id: str
    name: str
    harness: str
    place: str
    kind: str | None
    kind_version: str | None
    folder: str
    source: str
    model: str | None
    answered: str | None
    effort: str | None
    """The reasoning effort of the newest reply, else the one it started with; None where
    it is not known."""
    permission_mode: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """The permission mode it starts with; absent for the harness's own."""
    compact: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """The auto-compact size it starts with; absent for the harness's own."""
    warning: str | None
    """Shown to the person: a model other than the one asked for wrote the newest reply."""
    conversation: str | None
    terminal: str | None
    created: datetime
    active: datetime
    state: SessionState
    start_pending: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    """While starting, whether the original start operation is still being recorded."""
    waiting_for: WaitingFor | None = None
    since: datetime
    """When the state began."""
    reason: str | None = None
    """Why the session needs attention or its state is unknown."""
    resume_refused: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """Why an interrupted session cannot be resumed now: another session runs or may run
    its conversation, or its harness, place, machine, folder, model source or login is gone."""
    question: AgentQuestion | None = Field(default=None, exclude_if=lambda value: value is None)
    """The question it waits on, where its harness recognised it completely."""
    worktree: Worktree | None = Field(default=None, exclude_if=lambda value: value is None)
    run_in_proot: bool = False
    named_by: NamedBy = "person"
    context: ContextSize | None = Field(default=None, exclude_if=lambda value: value is None)
    """How full the conversation is, by its harness's own figures; absent where the harness
    cannot establish both the tokens it holds and the window it runs with."""
    wake: WakeInfo | None = Field(default=None, exclude_if=lambda value: value is None)
    """The wake its agent set for its current conversation (`kernel.wakes`); absent without."""
    sleep: Sleep | None = Field(default=None, exclude_if=lambda value: value is None)
    """Its sleep (`kernel.sessions.sleep`), pending until its agent's work has ended, or
    begun; absent while it is awake with none asked for."""
    answer_length: AnswerLength | None = Field(default=None, exclude_if=lambda value: value is None)
    """The length of answers its typed messages ask for (`kernel.sessions.setAnswerLength`);
    absent while it follows the default, `kernel.sessions.answerLength`."""
    switch: SwitchInfo | None = Field(default=None, exclude_if=lambda value: value is None)
    """A switch of its agent under way (`kernel.sessions.switch`), or the last one when it
    failed, until its agent runs again; absent otherwise."""
    fork: Forked | None = Field(default=None, exclude_if=lambda value: value is None)
    """For a fork (`kernel.sessions.fork`), the session it was forked from and when; absent
    for one started anew."""
    work: SessionWork | None = Field(default=None, exclude_if=lambda value: value is None)
    """What its running agent does beside its answers to the person: a compaction of the
    conversation under way and the commands and subagents still running in the background;
    absent when there is none or its harness cannot tell."""


DATED = r"(?:-\d{8}|-\d{4}-\d{2}-\d{2})?"
"""The date a model's dated id may end in, `-20261001` or `-2026-10-01`."""


def same_model(asked: str, answered: str) -> bool:
    """Whether the reply's model is the one asked for: that name or its dated id, also as
    a cloud names it, `eu.anthropic.<model>-v1:0` (`prices.REGION` and `prices.VERSION`)."""
    cloud = REGION.sub("", answered)
    return re.fullmatch(re.escape(asked) + DATED + f"(?:{VERSION})?", cloud) is not None


def warning(record: SessionRecord) -> str | None:
    if record.model is None or record.answered is None:
        return None
    if same_model(record.resolved_model or record.model, record.answered):
        return None
    return f"{record.model} was asked for, but the newest reply came from {record.answered}"


def session_info(  # noqa: PLR0913 - the record and what the open agent says of its state
    record: SessionRecord,
    state: SessionState,
    since: datetime,
    waiting_for: WaitingFor | None,
    reason: str | None,
    *,
    work: SessionWork | None = None,
) -> SessionInfo:
    fields = record.model_dump(include=set(SessionInfo.model_fields))
    fields["warning"] = warning(record)
    fields["wake"] = shown(record.wake, record.conversation, ended=record.ended is not None)
    fields["switch"] = None if record.switch is None else record.switch.shown()
    if (fork := record.fork) is not None:
        fields["fork"] = Forked(session=fork.session, name=fork.name, at=record.created)
    if asleep(record) and state in ("interrupted", "unknown"):
        state = "sleeping"
    if state == "starting" and record.start_operation is not None:
        fields["start_pending"] = not record.start_operation.finished
    fields["work"] = work if state in ("idle", "working", "waiting") else None
    return SessionInfo(**fields, state=state, since=since, waiting_for=waiting_for, reason=reason)


def asking(info: SessionInfo, question: Question | None) -> SessionInfo:
    """The session with the question its agent waits on."""
    if question is None:
        return info
    return info.model_copy(update={"question": AgentQuestion.of(question)})


class SessionRemoved(ApiModel):
    id: str


class NewSession(ApiModel):
    harness: str | None = None
    """The harness; without it, the kind's own."""
    place: str
    folder: str
    workspace: Literal["folder", "worktree"] = "folder"
    """Use the named folder directly or start in a new Git worktree."""
    worktree_branch: str | None = None
    """An explicit new branch for a worktree; absent, the session's default branch."""
    name: Name | None = None
    kind: str | None = None
    """A kind of agent, whose instructions the session starts with."""
    source: str | None = None
    """The model source; without it, the harness's default source."""
    model: str | None = None
    """One of the source's models for the harness; without it, the harness's default model
    (`kernel.sessionDefaults`) when the source gives it, else the harness's own."""
    effort: str | None = None
    """A reasoning effort the model takes; without it, the harness's default effort when
    the model takes it, else the harness's own."""
    permission_mode: str | None = None
    """One of the harness's permission modes; without it, the harness's default one."""
    compact: str | None = None
    """One of the harness's auto-compact sizes; without it, the harness's default one."""
    use_defaults: bool = True
    """Without a model, effort, permission mode or auto-compact size, take the harness's
    default; false leaves each one not named to the harness itself."""
    message: str | None = None
    """A first message for the agent, sent once it runs."""
    run_in_proot: bool = False
    """Use PRoot and a private home for this session's user settings."""
    trust_workspace: bool = False
    """Consent to ordinary workspace trust for this start's exact folder and account."""
    group: str | None = None
    """A group of the list (`kernel.sessionGroups`) the session goes into, at its end."""
    operation_key: OperationKey | None = None
    """Reuse this key to recover the same start if the result is lost."""

    def operation(self) -> StartOperation | None:
        if self.operation_key is None:
            return None
        intent = fingerprint(
            self.model_dump(mode="json", exclude_defaults=True, exclude={"operation_key"})
        )
        return StartOperation(key=self.operation_key, intent=intent)


class SessionInstructions(ApiModel):
    kind: str | None
    version: str | None
    text: str | None
    """The instructions the session started with; None without a kind."""
    files: list[str]
    """The paths of the kind's reference material it started with."""


async def plan_worktree(params: NewSession, place: Place, id: str) -> Worktree | None:
    if params.workspace == "folder":
        if params.worktree_branch is not None:
            raise refused("a worktree branch requires the worktree workspace")
        return None
    try:
        return await worktrees.plan(place, params.folder, id, branch=params.worktree_branch)
    except (OSError, PlaceError, worktrees.WorktreeError) as error:
        raise refused(str(error)) from error


def load(data: Path) -> tuple[dict[str, SessionRecord], Remainder]:
    return load_records(data / SESSIONS_FILE, "sessions", SessionRecord)


def save(
    data: Path,
    records: dict[str, SessionRecord],
    remaining: Remainder,
    files: KeptFiles,
) -> None:
    save_records(data / SESSIONS_FILE, "sessions", records, remaining, files)

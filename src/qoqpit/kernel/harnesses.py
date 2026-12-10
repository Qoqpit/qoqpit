"""Harnesses: the programs agents run in, described by what each delivers.

A harness delivers how to start and resume a session, its agent's state, its
conversation, its token use, a way to give the agent a message and a way to stop
the agent's turn. Each harness chooses where it takes them from: a terminal and the
harness's own files, the harness's own reports (hooks), or an agent control protocol.
A terminal is a capability a harness declares, never one the kernel assumes. A
harness reaches the place its agent runs in only through `Place`.
"""

from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol, runtime_checkable
from uuid import uuid4

from qoqpit.kernel.event_images import EventImage
from qoqpit.kernel.input_confirmation import InputPosition, WaitingInput
from qoqpit.kernel.kinds import Kind
from qoqpit.kernel.one_shot import OneShot
from qoqpit.kernel.places import Place, TerminalSpec
from qoqpit.kernel.start_choices import StartChoices
from qoqpit.kernel.terminal_order import TerminalInputOrder

Activity = Literal["starting", "working", "idle", "waiting", "ended"]
WaitingFor = Literal["question", "permission", "login"]
EventKind = Literal[
    "person", "assistant", "tool-call", "tool-result", "notice", "input-accepted", "command-result"
]
Delivery = Literal["delivered", "queued"]
ChangeKind = Literal["model", "effort", "compact", "compaction"]
ChangeResult = Literal["applied", "busy", "refused", "failed"]
INPUT_RECOVERY = (
    "The message may have reached the terminal. Later messages wait for it. "
    "Check the conversation. If the message is missing, submit the full draft in the terminal. "
    "If you cleared it, copy the exact waiting text from the conversation into the terminal "
    "and press Enter. Ending the terminal clears the waiting messages."
)


class HarnessError(Exception):
    pass


class SessionEndedError(HarnessError):
    """The session's agent has ended; it takes no more messages."""


@runtime_checkable
class WaitingInputSession(Protocol):
    """Optional entry point for harnesses whose local queue can remove a message."""

    async def send_waiting(self, message: WaitingInput) -> Delivery: ...


@runtime_checkable
class TerminalInputSession(Protocol):
    """Try the kernel's next waiting message once, without holding it in the harness."""

    async def try_input(self, message: WaitingInput) -> Delivery | None:
        """None when writing could not start. Once writing starts, the attempt owns its draft."""
        ...

    async def input_history(self) -> list["ConversationEvent"] | None:
        """Transcript evidence already written, or None while the transcript is unavailable."""
        ...


@runtime_checkable
class InputValidationSession(Protocol):
    def check_chat_input(self, text: str) -> str:
        """Validate before admission to the kernel queue and return the text to type."""
        ...


@runtime_checkable
class InputEventsSession(Protocol):
    def events_with_input(self) -> AsyncIterator["ConversationEvent"]:
        """The conversation and transcript evidence of prompts accepted for later turns."""
        ...


@dataclass(frozen=True)
class Model:
    id: str
    """The model's id as the harness is given it."""
    name: str
    """One line for people."""
    resolved: str | None = None
    """The model the replies name for this id, when the harness knows it and it differs,
    such as an alias's model or the model of a wider context window."""
    efforts: Sequence[str] = ()
    """The reasoning efforts the model takes, lowest first, as the harness names them
    (`high`); empty where the harness gives none."""


@dataclass(frozen=True)
class ModelReader:
    """How the kernel reads the models a harness's own login offers on one computer and
    account, for a harness whose models depend on them.

    The command runs in an empty folder of the place with the place's own environment, or
    in PRoot with the settings a new isolated session starts with. It must call no model,
    ask nothing, and leave no default model, trust decision or conversation behind. It
    exits 0 with output that `models` turns into the models, in the harness's own order,
    raising ValueError with a reason safe to show the person when it cannot; 127 says its
    program is not installed there, and on another exit status its last error line is why.
    """

    command: Sequence[str]
    models: Callable[[bytes], Sequence[Model]]
    time_limit: float = 30.0


@dataclass(frozen=True)
class Changes:
    """What a running session of the harness can change for itself: a model or an effort
    for that session only, never a default of the harness's new sessions, in its own
    settings or anywhere else. A model change is offered only under the harness's own
    login. `compaction` compacts the conversation now, in the harness's own way."""

    kinds: frozenset[ChangeKind]
    efforts: Sequence[str] = ()
    """The efforts offered while the model in use is not known, lowest first."""
    compact: Sequence[str] = ()
    """The auto-compact sizes it takes (`auto`, `200k`, `1m`), for `compact`."""
    compact_kept: bool = False
    """Whether the harness also keeps an auto-compact size it is given for that model in its
    own settings, so that its later sessions of that model on that computer and account do."""


@dataclass(frozen=True)
class Change:
    """A change asked of a running session, which the kernel gives it while it is idle."""

    kind: ChangeKind
    value: str
    """The model's id, the effort as the harness names it, the auto-compact size, or `now`."""
    model: Model | None = None
    """For a model change the model chosen; for an effort the model in use, when known."""
    effort: str | None = None
    """The effort in use, which a model change keeps where the new model takes it."""
    models: Sequence[Model] = ()
    """Every model offered, in the harness's order, for a picker that shows only part."""


@dataclass(frozen=True)
class ChangeOutcome:
    """`applied` once the harness's own record or screen confirms it, `busy` while the
    agent cannot take it yet (a draft in its message box, a question open), `refused`
    when the harness does not offer it, and `failed` when the outcome is unclear."""

    result: ChangeResult
    reason: str | None = None
    """Why it is not applied, in words safe to show the person."""
    model: str | None = None
    """The model the harness confirmed in use, when it says."""
    effort: str | None = None
    """The effort the harness confirmed in use, when it says."""
    before: int | None = None
    after: int | None = None
    """For a compaction, the tokens the conversation held before it and after, when known."""


@runtime_checkable
class ChangingSession(Protocol):
    """A session of a harness that declares `Capabilities.changes`."""

    async def change(self, change: Change) -> ChangeOutcome:
        """Make the change for this session only, as the person would in the harness's
        own way that keeps no default; called only while the agent is idle."""
        ...


@dataclass(frozen=True)
class Login:
    """How this harness checks and can carry its own login.

    The noninteractive probe runs in the launch folder with the place's own environment. Its command
    contains no credentials. It exits 0 for an existing login, 1 for a definite absence, 3 if login
    is required but cannot be carried, or 4 to use an explicitly configured native authentication
    path. Another status means the probe cannot decide. It must neither sign in nor refresh an
    account.

    When defined, `transfer` returns the private login material to carry from the kernel's computer,
    or raises HarnessError with a reason safe to show to the person. It carries credentials suited
    to use on another computer or a native bootstrap whose documented refresh behavior the person
    has accepted."""

    probe: Sequence[str]
    transfer: Callable[[], "LoginTransfer"] | None = None


EndpointProvider = Literal["anthropic", "openai", "github"]


@dataclass(frozen=True)
class Endpoint:
    """How a harness's program is pointed at a model source's API endpoint: the vendor it
    speaks and the environment variables it reads the address and the key from.

    A gateway may give the key in a variable of its own and may need a path after the
    address. A harness whose program has no address variable leaves `address` None.
    """

    provider: EndpointProvider
    """The API's vendor; a source's kind suits the harnesses whose endpoint speaks it."""
    address: str | None = None
    """The variable it reads an endpoint's address from; None where it has none."""
    key: str = ""
    """The variable it reads the key from."""
    gateway_key: str = ""
    """The variable it reads a gateway's key from, where that is not `key`."""
    gateway_suffix: str = ""
    """What a gateway's address needs after it for this harness, such as `/v1`."""


@dataclass(frozen=True)
class Capabilities:
    """What a harness can do, declared once."""

    terminal: bool
    """Whether its agent runs in a terminal a person can attach to."""
    resume: bool
    """Whether it can start a session from an earlier conversation."""
    reports_state: bool
    """Whether the harness itself reports its agent's state, rather than it being read
    off the agent's screen or files."""
    models: Sequence[Model] = ()
    login: Login | None = field(default=None, kw_only=True)
    model_reader: ModelReader | None = field(default=None, kw_only=True)
    """Reads the models of its own login on each computer and account, in place of
    `models`; the kernel checks a model against that reading before a launch."""
    stop_waiting_for_permission: bool = field(default=False, kw_only=True)
    """Whether Stop may request cancellation while a permission is pending."""
    workspace_trust_on_start: bool = field(default=False, kw_only=True)
    """Whether Start can express consent to trust the selected workspace."""
    changes: Changes | None = field(default=None, kw_only=True)
    """What its running sessions can change for themselves; None for nothing."""
    one_shot: OneShot | None = field(default=None, kw_only=True)
    """Asks its smallest model one question; without it, the kernel asks none."""
    start: StartChoices | None = field(default=None, kw_only=True)
    """What a new session can start with besides its model; None for nothing."""
    endpoint: Endpoint | None = field(default=None, kw_only=True)
    """The API endpoint its program reads the address and the key from, in the variables
    named there; None for a harness that takes none."""


FILES = "{files}"
"""In a source's environment and options: the folder its files were written to."""


@dataclass(frozen=True)
class LoginTransfer:
    """Private launch environment, private files, or both.

    Files start in a new private launch folder, away from any existing login.
    Values in the environment can reference their directory with `{files}`.
    No credential content belongs in a key, path or command.

    An optional installer can install those files as the program's native login.
    It must check the existing login again and leave it alone, create files atomically
    for the owner alone, and exit 0 when the program's own check reports a login
    or 4 when it should start with an explicitly configured authentication path.
    The installer sees the staged folder as `{files}` in its arguments. The kernel
    removes the staged files after the installer finishes.
    """

    environment: Mapping[str, str] = field(default_factory=dict, repr=False)
    files: Mapping[str, bytes] = field(default_factory=dict, repr=False)
    installer: Sequence[str] = ()


@dataclass(frozen=True)
class SourceLaunch:
    """What a harness must be started with to use a source.

    `secrets` are environment variables whose values never leave the harness's process:
    they are kept in no record, shown by no method and written to no log. Options are
    not secret. `files` are written into a private folder of the place before the
    launch, and `{files}` in a value or an option stands for that folder.
    """

    environment: Mapping[str, str] = field(default_factory=dict)
    secrets: Mapping[str, str] = field(default_factory=dict)
    options: Sequence[str] = ()
    files: Mapping[str, bytes] = field(default_factory=dict)


@dataclass(frozen=True)
class LaunchRequest:
    session: str
    """The kernel's id of the session."""
    folder: str
    """The working folder, in the place's file system."""
    model: str | None = None
    """One of the harness's models; None for its own default."""
    instructions: str | None = None
    """The instructions the agent starts with: its kind's text and any kernel guidance."""
    resume: str | None = None
    """The conversation to resume, for a harness that can."""
    kind_folder: str | None = None
    """For a session of a kind, a folder in the place holding the same text as
    `instructions.md` and any reference material under `reference/`. The harness
    makes that material known to its agent in its own way."""
    source: SourceLaunch | None = field(default=None, kw_only=True)
    """What the session's model source adds: its environment and secrets go into the
    launch's environment, its options into the command, where the program takes
    options. None for the harness's own login, where `model` is one of the harness's
    own; with a source, `model` is one the source gives and is taken as it is. The
    source's files are already written, and `{files}` replaced, when the harness gets it."""
    effort: str | None = field(default=None, kw_only=True)
    permission_mode: str | None = field(default=None, kw_only=True)
    compact: str | None = field(default=None, kw_only=True)
    """The effort, permission mode and auto-compact size the session starts with, each
    one the harness offers (`Capabilities.start`), or None for the harness's own."""


@dataclass(frozen=True)
class Launch:
    """What to run in a place to start a session."""

    command: Sequence[str]
    """The program and its arguments, not a shell line."""
    folder: str
    environment: Mapping[str, str] = field(default_factory=dict)
    conversation: str | None = None
    """The conversation's id, when the harness fixes it at launch."""

    def __post_init__(self) -> None:
        if not self.command:
            raise ValueError("a launch needs a command")

    def terminal(
        self, name: str, width: int = 80, height: int = 24, *, secret: Collection[str] = ()
    ) -> TerminalSpec:
        """The terminal that runs this launch, for a harness that declares one; the
        environment variables `secret` go to it as secrets."""
        environment = {k: v for k, v in self.environment.items() if k not in secret}
        secrets = {k: v for k, v in self.environment.items() if k in secret}
        return TerminalSpec(
            name, self.command, self.folder, environment, width, height, secrets=secrets
        )


@dataclass(frozen=True)
class Running:
    """A session that was launched: what a harness opens to deliver its state and
    conversation."""

    session: str
    launch: Launch
    terminal: str | None = None
    """The place's terminal it runs in, for a harness that declares one."""
    terminal_input: TerminalInputOrder | None = field(default=None, repr=False, compare=False)
    """The order of terminal API writes while the kernel is following this session."""
    trust_workspace: bool = field(default=False, kw_only=True)
    """The person consented to ordinary workspace trust when starting this agent."""
    side_chat: bool = field(default=False, kw_only=True)
    """A side chat's agent, whose questions a harness leaves to the person."""


@dataclass(frozen=True)
class AgentState:
    activity: Activity
    since: datetime
    """When the activity began."""
    waiting_for: WaitingFor | None = None
    """What the agent waits for from the person; `login`: its harness says it is signed out."""
    reason: str | None = field(default=None, kw_only=True)
    """A reason the harness can give for its current activity."""

    def __post_init__(self) -> None:
        if (self.activity == "waiting") != (self.waiting_for is not None):
            raise ValueError("an agent waits for something exactly while it is waiting")


@dataclass(frozen=True)
class Usage:
    """The tokens of one reply, by kind, and the model that wrote it.

    A reply reported again, as a harness may while the reply grows, carries its newest
    counts; the kernel keeps the newest figures of each reply and never adds them up.
    """

    reply: str
    """The reply's id, the same for every part of the reply."""
    model: str
    """The model that wrote the reply, exactly as the reply names it."""
    fresh_input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0
    at: datetime | None = None
    """When the reply was written, when the harness knows it."""
    cache_write_1h: int = 0
    """The part of `cache_write` known to have a one-hour lifetime."""
    is_subagent: bool = False
    """A subagent's model does not name the model answering in the main conversation."""
    effort: str | None = None
    """The reasoning effort the reply was written with, as the harness's own record names
    it (`high`); None where the harness records none."""

    @property
    def input(self) -> int:
        """The input as the person sees it: fresh input, cache writes and cache reads."""
        return self.fresh_input + self.cache_write + self.cache_read


@runtime_checkable
class BackgroundUsage(Protocol):
    @property
    def background_usage_interval(self) -> float:
        """Seconds between usage readings even while the main conversation waits or idles."""
        ...


@dataclass(frozen=True)
class ConversationEvent:
    """One event of a conversation: `person`, the person's message, and `assistant`, the
    agent's words, in `text`; `tool-call`, the agent calls `tool` with its input in `text`, as
    JSON; `tool-result`, the output of the call `call`, in `text`. Pictures are in `images`."""

    id: str
    """Stable: the same event has the same id every time it is read."""
    kind: EventKind
    at: datetime
    text: str = ""
    reply: str | None = None
    """For the agent's words and tool calls: the reply they are part of."""
    tool: str | None = None
    call: str | None = None
    """For a tool call and its result: the call's id."""
    error: bool = False
    """For a tool result: whether the tool failed."""
    position: InputPosition | None = None
    """For input: the start of its record in the followed transcript."""
    result: str | None = None
    """For a command result: what the harness reported about the submitted text."""
    images: tuple[EventImage, ...] = ()
    """For the person's message, the pictures sent with it; for a tool result, its own."""


def uncertain_input_notice() -> ConversationEvent:
    """Report unconfirmed input found after the send request had already returned."""
    return ConversationEvent(f"input-{uuid4().hex}", "notice", datetime.now(UTC), INPUT_RECOVERY)


@runtime_checkable
class HarnessSession(Protocol):
    """One launched session, as its harness delivers it.

    A person's message appears in the conversation once, when the agent takes it. A turn that
    ends with a question to the person is waiting for the person, even where the
    harness itself calls it idle.
    """

    async def state(self) -> AgentState: ...

    def states(self) -> AsyncIterator[AgentState]:
        """The current state, then each new one as it comes; ends after `ended`."""
        ...

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        """Every event after the event `after`, or from the start, in order, then each
        new one as it comes; ends once the agent has ended and every event was given.
        `ValueError` when there is no event `after`."""
        ...

    async def usage(self) -> list[Usage]:
        """The usage of every reply so far, once per reply, in order."""
        ...

    async def conversation(self) -> str | None:
        """The id to resume this conversation from; None while there is none yet."""
        ...

    async def send(self, text: str) -> Delivery:
        """Give the agent a message: `delivered` when it was not working, `queued` when
        it takes it later. The kernel uses `TerminalInputSession` when available so it
        can keep the queue. `SessionEndedError` after the end.
        For terminal input, propagate `InputUncertainError` if acceptance is unconfirmed."""
        ...

    async def stop(self) -> None:
        """Stop the agent's current turn; nothing when it is not working."""
        ...

    async def end(self) -> None:
        """End the agent's program, returning once it has ended, when the state is
        `ended`; nothing once it has. `HarnessError` when it cannot be ended. The kernel
        ends an agent that runs in a terminal by ending the terminal."""
        ...


@runtime_checkable
class Harness(Protocol):
    """A harness.

    `id` is lowercase letters, digits and dashes, starting with a letter; `name` is one
    line for people.
    """

    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def capabilities(self) -> Capabilities: ...

    async def launch(self, request: LaunchRequest, place: Place) -> Launch:
        """What to run in `place` to start the session, or resume it from
        `request.resume`; `ValueError` for a model it does not offer or a resume it
        cannot do. Files the launch needs are prepared in the place here, under the
        session's id."""
        ...

    def open(self, running: Running, place: Place) -> AbstractAsyncContextManager[HarnessSession]:
        """Deliver a launched session for as long as the context lasts. A session may be
        opened again, after the kernel restarts, and delivers the same conversation."""
        ...


HARNESSES: Kind[Harness] = Kind("harnesses", Harness, lambda harness: harness.id)

"""A scripted fake harness, and the steps a script is made of.

A test tells a fake session which states and events to produce by playing steps:

    async with harness.open(running, place) as session:
        await session.send("Fix the test")
        harness.session(running.session).play(
            Takes("Fix the test"),
            Says("Fixed.", Usage("r1", "fake-small", fresh_input=10, output=3)),
            Finishes(),
        )

Given `answer`, the fake plays it by itself for every message it takes. It needs no
terminal and no real agent, and it never touches the place it is opened in.
"""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import astuple, dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from qoqpit.kernel.event_images import EventImage
from qoqpit.kernel.harness_commands import Command
from qoqpit.kernel.harness_context import Context
from qoqpit.kernel.harness_setup import HarnessSetup
from qoqpit.kernel.harnesses import (
    Activity,
    AgentState,
    Capabilities,
    Change,
    ChangeOutcome,
    Changes,
    ConversationEvent,
    Delivery,
    Launch,
    LaunchRequest,
    Login,
    Model,
    Running,
    SessionEndedError,
    SourceLaunch,
    Usage,
    WaitingFor,
)
from qoqpit.kernel.input_confirmation import FileBoundary, InputPosition, WaitingInput
from qoqpit.kernel.places import Place
from qoqpit.kernel.start_choices import PermissionMode, Start, StartChoices
from qoqpit.testing.fake_log import Log
from qoqpit.testing.side_work_steps import FakeSideWork, SideStep

if TYPE_CHECKING:
    import anyio


@dataclass(frozen=True)
class Takes:
    """The agent takes a message of the person's and starts working on it."""

    text: str
    position: InputPosition | None = None
    images: tuple[EventImage, ...] = ()


@dataclass(frozen=True)
class Says:
    """The agent writes words, as part of a reply."""

    text: str
    usage: Usage


@dataclass(frozen=True)
class Asks:
    """The agent asks the person a question, as part of a reply."""

    text: str
    usage: Usage


@dataclass(frozen=True)
class Calls:
    """The agent calls a tool, with its input as JSON, as part of a reply."""

    tool: str
    input: str
    call: str
    usage: Usage


@dataclass(frozen=True)
class AsksPermission:
    """The agent calls a tool and waits for the person to allow it."""

    tool: str
    input: str
    call: str
    usage: Usage


@dataclass(frozen=True)
class Returns:
    """A tool call returns its output."""

    call: str
    output: str
    error: bool = False
    images: tuple[EventImage, ...] = ()


@dataclass(frozen=True)
class Finishes:
    """The turn ends, and the harness reports its agent idle."""


@dataclass(frozen=True)
class SignedOut:
    """The harness says its agent is not signed in, with where to sign in; the agent takes no
    message until a turn ends (`Finishes`)."""

    reason: str


@dataclass(frozen=True)
class Interrupted:
    """The turn ends because the agent was told to stop."""


@dataclass(frozen=True)
class Ends:
    """The agent's program ends."""


TurnStep = Takes | Says | Asks | Calls | AsksPermission | Returns | Finishes | Interrupted | Ends
Step = TurnStep | SignedOut | SideStep
Answer = Callable[[str], Sequence[Step]]
"""What an agent does with a message it takes, after taking it."""

READY = HarnessSetup(installed=True, version="1.0.0", login=True)
"""What the fake harness finds of its program unless a test says otherwise."""
CAPABILITIES = Capabilities(
    terminal=False,
    resume=True,
    reports_state=True,
    models=(Model("fake-small", "Fake small"), Model("fake-large", "Fake large")),
)
CHANGING = replace(
    CAPABILITIES,
    models=(
        Model("fake-small", "Fake small", efforts=("low", "high")),
        Model("fake-large", "Fake large", efforts=("low", "medium", "high")),
    ),
    changes=Changes(frozenset({"model", "effort", "compact"}), compact=("auto", "200k")),
)
"""A fake whose running sessions change their model, effort and auto-compact size."""
COMPACTS = replace(
    CHANGING,
    changes=Changes(
        frozenset({"model", "effort", "compact", "compaction"}), compact=("auto", "200k")
    ),
)
"""A fake whose running sessions also compact their conversation when asked."""


def fake_options(start: Start) -> list[str]:
    """The fake agent's start options for a session's choices."""
    options = ("--model", "--effort", "--permission-mode", "--compact")
    named = zip(options, astuple(start), strict=True)
    return [word for option, value in named if value is not None for word in (option, value)]


STARTING = replace(
    CHANGING,
    start=StartChoices(
        "fake-agent",
        fake_options,
        ("low", "medium", "high"),
        (
            PermissionMode("ask", "Ask", "Asks before each change."),
            PermissionMode("auto", "Auto", "Acts without asking.", unattended=True),
        ),
        ("auto", "200k"),
    ),
)
"""A fake that also starts a session with an effort, a permission mode and an auto-compact
size."""


def now() -> datetime:
    return datetime.now(UTC)


class FakeSession(FakeSideWork):
    """One session of the fake harness: what it was told to produce, what it was given and what it
    does beside its answers (`FakeSideWork`). `received` holds every message sent to it, `queue`
    models the agent's own native queue, and `stops` counts the times it was told to stop while
    working; `conversation_id` is the conversation it reports. `changed` holds every change it
    was given, and `outcomes` the outcomes it gives them in turn, `applied` after them; while
    `holding` is set, a change waits for it. `measured` is the context it reports, and `offered`
    the commands and skills. `events_named` begins the ids of its conversation's events. It
    starts with `history` and the usage of its `replies`, as a copy of a conversation holds
    them."""

    def __init__(
        self,
        id: str,
        conversation: str,
        answer: Answer | None,
        history: Sequence[ConversationEvent] = (),
        replies: Sequence[Usage] = (),
    ) -> None:
        self.id = id
        self.events_named = id
        self.received: list[str] = []
        self.queue: list[str] = []
        self.stops = 0
        self.changed: list[Change] = []
        self.outcomes: list[ChangeOutcome] = []
        self.holding: anyio.Event | None = None
        self.measured: Context | None = None
        self.offered: list[Command] = []
        self.conversation_id = conversation
        self._answer = answer
        self._events: Log[ConversationEvent] = Log()
        self._events.items.extend(history)
        self._states: Log[AgentState] = Log()
        self._states.add(AgentState("idle", now()))
        self._usage: dict[str, Usage] = {usage.reply: usage for usage in replies}
        self._asked = False
        self.native_receipts = True
        self.transcript = f"fake:{conversation}"

    def play(self, *steps: Step) -> None:
        for step in steps:
            if isinstance(step, SignedOut):
                self._states.add(AgentState("waiting", now(), "login", reason=step.reason))
            else:
                self._play(step)

    def _play(self, step: TurnStep | SideStep) -> None:
        match step:
            case Takes(text, position, images):
                if text in self.queue:
                    self.queue.remove(text)
                self._events.add(
                    ConversationEvent(
                        self._next_id(),
                        "person",
                        now(),
                        text,
                        position=position or self._position(),
                        images=list(images) if images else [],
                    )
                )
                self._become("working")
            case Says(text, usage) | Asks(text, usage):
                reply = self._count(usage)
                self._events.add(
                    ConversationEvent(self._next_id(), "assistant", now(), text, reply)
                )
                self._asked = isinstance(step, Asks)
            case Calls(tool, text, call, usage) | AsksPermission(tool, text, call, usage):
                reply = self._count(usage)
                id = self._next_id()
                self._events.add(ConversationEvent(id, "tool-call", now(), text, reply, tool, call))
                if isinstance(step, AsksPermission):
                    self._become("waiting", "permission")
            case Returns(call, output, error, images):
                id = self._next_id()
                result = ConversationEvent(id, "tool-result", now(), output, call=call, error=error)
                self._events.add(replace(result, images=list(images) if images else []))
                self._become("working")
            case Finishes() | Interrupted():
                asked = self._asked and isinstance(step, Finishes)
                self._become(*(("waiting", "question") if asked else ("idle", None)))
                self._take_queued()
            case Ends():
                self._become("ended")
                self._events.close()
                self._states.close()
            case _:
                for event in self.played(step, self._next_id(), now()):
                    self._events.add(event)

    def _next_id(self) -> str:
        return f"{self.events_named}-{len(self._events.items) + 1}"

    def _position(self) -> InputPosition:
        return InputPosition(self.transcript, len(self._events.items))

    def _count(self, usage: Usage) -> str:
        self._usage[usage.reply] = usage
        return usage.reply

    def _become(self, activity: Activity, waiting_for: WaitingFor | None = None) -> None:
        current = self._states.items[-1]
        if activity == "working":
            self._asked = False
        if (current.activity, current.waiting_for) != (activity, waiting_for):
            self._states.add(AgentState(activity, now(), waiting_for))

    def _take_queued(self) -> None:
        if self._answer is not None and self.queue:
            self._take(self.queue[0])

    def _take(self, text: str) -> None:
        assert self._answer is not None
        self.play(Takes(text), *self._answer(text))

    @property
    def history(self) -> list[ConversationEvent]:
        """The events of the conversation so far."""
        return list(self._events.items)

    @property
    def ended(self) -> bool:
        return self._activity == "ended"

    @property
    def _activity(self) -> Activity:
        return self._states.items[-1].activity

    async def state(self) -> AgentState:
        return self._states.items[-1]

    def states(self) -> AsyncIterator[AgentState]:
        return self._states.follow(len(self._states.items) - 1)

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        ids = [event.id for event in self._events.items]
        if after is not None and after not in ids:
            raise ValueError(f"no event {after!r}")
        return self._conversation(0 if after is None else ids.index(after) + 1)

    async def _conversation(self, start: int) -> AsyncIterator[ConversationEvent]:
        async for event in self._events.follow(start):
            if event.kind != "input-accepted":
                yield event

    def events_with_input(self) -> AsyncIterator[ConversationEvent]:
        return self._events.follow(0)

    async def usage(self) -> list[Usage]:
        return list(self._usage.values())

    async def conversation(self) -> str | None:
        return self.conversation_id

    async def send(self, text: str) -> Delivery:
        if self._activity == "ended":
            raise SessionEndedError(self.id)
        self.received.append(text)
        if self._activity == "working":
            self.queue.append(text)
            if self.native_receipts:
                self._events.add(
                    ConversationEvent(
                        self._next_id(), "input-accepted", now(), text, position=self._position()
                    )
                )
            return "queued"
        if self._answer is not None:
            self._take(text)
        return "delivered"

    async def try_input(self, message: WaitingInput) -> Delivery | None:
        if self.ended:
            raise SessionEndedError(self.id)
        if self._states.items[-1].waiting_for == "login":
            return None
        if not await message.begin_paste(
            FileBoundary(self.transcript, size=self._position().offset)
        ):
            return None
        delivery = await self.send(message.text)
        message.state = "accepted"
        return delivery

    async def input_history(self) -> list[ConversationEvent]:
        return list(self._events.items)

    async def stop(self) -> None:
        if self._activity == "working":
            self.stops += 1
            if self._answer is not None:
                self.play(Interrupted())

    async def end(self) -> None:
        if not self.ended:
            self.play(Ends())

    async def context(self) -> Context | None:
        return self.measured

    async def commands(self) -> list[Command]:
        return self.offered

    async def change(self, change: Change) -> ChangeOutcome:
        self.changed.append(change)
        if self.holding is not None:
            await self.holding.wait()
        return self.outcomes.pop(0) if self.outcomes else ChangeOutcome("applied")


def launched(launch: Launch | None) -> tuple[object, ...] | None:
    """A launch without its environment, which the kernel keeps without secrets."""
    return None if launch is None else (launch.command, launch.folder, launch.conversation)


class FakeHarness:
    """A harness whose sessions do what the test plays, kept by session id so that a
    session opened again delivers the same conversation. A session that has ended and
    is opened with a new launch, as a resumed one is, is a new agent, which continues
    the conversation so far when it resumes it.

    `program`, when set, is what its launches run in place of `fake-agent`, with the
    same arguments, for a test whose place runs it. `setup` is what it says it found of
    its program for the set-up checklist, which a test may change. With `own_event_ids`,
    its sessions' events have ids of their own, beginning with its id, as another harness's
    conversation of the same session has; otherwise they begin with the session's id."""

    def __init__(  # noqa: PLR0913 - its id, name and capabilities, how it answers, and two options
        self,
        id: str = "fake",
        name: str = "Fake",
        capabilities: Capabilities = CAPABILITIES,
        answer: Answer | None = None,
        *,
        login: Login | None = None,
        own_event_ids: bool = False,
    ) -> None:
        self._id, self._name = id, name
        self.own_event_ids = own_event_ids
        self.setup = READY
        self._capabilities = capabilities if login is None else replace(capabilities, login=login)
        self._answer = answer
        self.sessions: dict[str, FakeSession] = {}
        self.launches: dict[str, Launch] = {}
        self.program: Sequence[str] | None = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    @property
    def capabilities(self) -> Capabilities:
        return self._capabilities

    async def check_setup(self) -> HarnessSetup:
        return self.setup

    async def launch(self, request: LaunchRequest, place: Place) -> Launch:  # noqa: ARG002 - the fake prepares no files
        offered = {model.id for model in self._capabilities.models}
        source = request.source or SourceLaunch()
        checked = request.source is not None or self._capabilities.model_reader is not None
        if not checked and request.model is not None and request.model not in offered:
            raise ValueError(f"{self._id} offers no model {request.model!r}")
        if request.resume is not None and not self._capabilities.resume:
            raise ValueError(f"{self._id} cannot resume a conversation")
        conversation = request.resume or f"conversation-{request.session}"
        command = ["fake-agent", *source.options, "--conversation", conversation]
        if request.resume is not None:
            command.append("--resume")
        command += fake_options(Start.of(request))
        environment = {"FAKE_SESSION": request.session, "FAKE_COMMAND": " ".join(command)}
        environment |= {**source.environment, **source.secrets}
        if request.instructions is not None:
            environment["FAKE_INSTRUCTIONS"] = request.instructions
        program = None if self.program is None else [*self.program, *command[1:]]
        return Launch(program or command, request.folder, environment, conversation)

    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[FakeSession]:  # noqa: ARG002 - the fake reads nothing from the place
        session = self.sessions.get(running.session)
        again = launched(self.launches.get(running.session)) == launched(running.launch)
        if session is None or (session.ended and not again):
            conversation = running.launch.conversation or f"conversation-{running.session}"
            resumed = session is not None and session.conversation_id == conversation
            history = session.history if session is not None and resumed else []
            session = FakeSession(running.session, conversation, self._answer, history)
            if self.own_event_ids:
                session.events_named = f"{self._id}-{running.session}"
            self.sessions[running.session] = session
            self.launches[running.session] = running.launch
        yield session

    def session(self, id: str) -> FakeSession:
        """The session `id`, once opened, for a test to play steps in."""
        return self.sessions[id]

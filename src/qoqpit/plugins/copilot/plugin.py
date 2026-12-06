"""Copilot's terminal, session events and model catalog. See docs/harnesses.md."""

import asyncio
import os
import re
import runpy
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import NamedTuple, Protocol, cast
from uuid import UUID, uuid4

import anyio

import qoqpit.plugin_api as api
from qoqpit.plugin_api import AgentState, ConversationEvent, Usage, WaitingFor

WRAPPER = Path(__file__).with_name("launch.py").read_bytes()
NATIVE = runpy.run_path(str(Path(__file__).with_name("native.py")))
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
COMPACT_PASTE = re.compile(r"\[Paste #\d+ - \d+ lines\]")
STOP, CANCEL = b"\x03", b"\x1b"
WRAPPER_COMMAND = ("python3", "-I")
PASTE_WAIT = 0.3


class Screen(NamedTuple):
    draft: str | None = None
    working: bool = False
    waiting: WaitingFor | None = None
    tool_permission: bool = False


class ScreenReader(Protocol):
    def __call__(
        self, raw: bytes, *, joined: bool = False
    ) -> tuple[str | None, bool, WaitingFor | None, bool]: ...


read_screen = cast(
    "ScreenReader",
    runpy.run_path(str(Path(__file__).with_name("screen.py")))["screen_of"],
)


class EventLog(Protocol):
    events: list[ConversationEvent]
    ids: dict[str, int]
    replies: dict[str, Usage]
    turn: str
    last: str
    abort: str
    working: bool
    permissions: dict[str, tuple[str, str]]
    cancelled: set[str]
    questions: set[str]

    def add(self, event: ConversationEvent) -> None: ...
    def take(self, raw: bytes) -> datetime | None: ...


Log: Callable[[], EventLog] = runpy.run_path(str(Path(__file__).with_name("events.py")))["Log"]


@dataclass
class Copilot:
    models: tuple[api.Model, ...] = ()
    poll: float = 0.5
    confirm: float = 5
    id: str = "copilot"
    name: str = "GitHub Copilot"

    @property
    def capabilities(self) -> api.Capabilities:
        return cast("api.Capabilities", NATIVE["capabilities"](self.models))

    async def launch(self, request: api.LaunchRequest, place: api.Place) -> api.Launch:
        if request.source is None and request.model not in {
            None,
            *(model.id for model in self.models),
        }:
            raise ValueError(f"GitHub Copilot offers no model {request.model!r}")
        conversation = str(uuid4()) if request.resume is None else request.resume
        valid = False
        with suppress(ValueError):
            valid = str(UUID(conversation)) == conversation
        if not valid:
            raise ValueError(f"GitHub Copilot cannot resume {request.resume!r}")
        return await self.prepare(request, place, conversation)

    async def prepare(
        self, request: api.LaunchRequest, place: api.Place, conversation: str
    ) -> api.Launch:
        source = request.source or api.SourceLaunch()
        files = {"launch.py": WRAPPER}
        agent = f"qoqpit-{request.session}"
        if request.instructions:
            body = request.instructions
            if request.kind_folder:
                body += f"\n\nYour reference material is under {request.kind_folder}/reference."
            profile = (
                "---\ndescription: Qoqpit session instructions\n"
                "disable-model-invocation: true\ninclude-custom-instructions: true\n---\n"
            )
            files[f".github/agents/{agent}.agent.md"] = (profile + body + "\n").encode()
        folder = await place.prepare(request.session, files)
        fixed_id = "--session-id" if request.resume is None else "--resume"
        command = [
            *WRAPPER_COMMAND,
            f"{folder}/launch.py",
            conversation,
            *source.options,
            f"{fixed_id}={conversation}",
        ]
        if request.instructions:
            command += ["--add-dir", folder, "--agent", agent]
        if request.model is not None:
            command += ["--model", request.model]
        return api.Launch(
            command, request.folder, {**source.environment, **source.secrets}, conversation
        )

    @asynccontextmanager
    async def open(self, running: api.Running, place: api.Place) -> AsyncIterator["Session"]:
        session = Session(running, place, self)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(session.follow)
            tasks.start_soon(session.watch)
            try:
                yield session
            finally:
                tasks.cancel_scope.cancel()


class Session:
    def __init__(self, running: api.Running, place: api.Place, harness: Copilot) -> None:
        terminal, launch = running.terminal, running.launch
        prefix = tuple(launch.command[: len(WRAPPER_COMMAND)])
        if terminal is None or launch.conversation is None or prefix != WRAPPER_COMMAND:
            raise api.HarnessError("GitHub Copilot needs its terminal and launch")
        self.terminal, self.place, self.harness = terminal, place, harness
        self.conversation_id = launch.conversation
        self.metadata = str(PurePosixPath(launch.command[2]).with_name("transcript"))
        self.path: str | None = None
        self.log = Log()
        self.screen = Screen()
        self.history = [AgentState("idle", datetime.now(UTC))]
        self.changed, self.typing = anyio.Event(), anyio.Lock()
        self.following = anyio.CancelScope()
        self.ended = False
        self.draft: api.WaitingInput | None = None
        self.draft_visible = False
        self.sent: api.WaitingInput | None = None
        self.input, self.lines = api.InputConfirmation(), 0
        self.attempted: set[str] = set()

    def publish(self, at: datetime) -> None:
        waiting = self.screen.waiting
        if self.log.permissions:
            waiting = "permission"
        elif self.log.questions:
            waiting = "question"
        if self.ended:
            state = AgentState("ended", at)
        elif waiting:
            state = AgentState("waiting", at, waiting)
        elif self.log.working:
            state = AgentState("working", at)
        elif api.asks(self.log.last):
            state = AgentState("waiting", at, "question")
        else:
            state = AgentState("idle", at)
        previous = self.history[-1]
        if (state.activity, state.waiting_for) != (previous.activity, previous.waiting_for):
            self.history.append(
                AgentState(state.activity, max(at, previous.since), state.waiting_for)
            )
        self.changed.set()
        self.changed = anyio.Event()

    async def locate(self) -> str | None:
        if self.path is None:
            with suppress(FileNotFoundError):
                value = (await self.place.read_file(self.metadata)).decode()
                if PurePosixPath(value).is_absolute():
                    self.path = value
        return self.path

    def take(self, path: str, index: int, line: bytes) -> None:
        if index < self.lines:
            return
        self.lines += 1
        self.input.read(path, line)
        before = len(self.log.events)
        if (at := self.log.take(line)) is not None:
            if len(self.log.events) > before and self.log.events[before].kind == "person":
                event = self.log.events[before]
                self.log.events[before] = replace(event, position=self.input.record)
                text = event.text.strip()
                if self.matches(self.sent, text):
                    self.sent = None
                elif self.matches(self.draft, text):
                    self.release_draft()
            self.publish(at)

    def matches(self, message: api.WaitingInput | None, text: str) -> bool:
        return (
            message is not None
            and not message.ambiguous
            and text == message.text.strip()
            and (message.boundary is None or message.boundary.after_paste(self.input.record))
        )

    async def follow(self) -> None:
        with self.following:
            while not self.ended:
                with suppress(api.PlaceError):
                    if (path := await self.locate()) is not None:
                        index = 0
                        async for line in self.place.follow(path, from_start=True):
                            self.take(path, index, line)
                            index += 1
                await anyio.sleep(self.harness.poll)

    async def watch(self) -> None:
        while not self.ended:
            with suppress(api.PlaceError):
                if not any(
                    t.name == self.terminal and t.alive for t in await self.place.terminals()
                ):
                    self.following.cancel()
                    await self.input_history()
                    self.ended = True
                    self.publish(datetime.now(UTC))
                    return
                async with self.typing, self.place.attach(self.terminal) as terminal:
                    await self.look(terminal)
            await anyio.sleep(self.harness.poll)

    async def input_history(self) -> list[ConversationEvent] | None:
        with suppress(FileNotFoundError):
            if (path := await self.locate()) is not None:
                lines = (await self.place.read_file(path)).split(b"\n")[:-1]
                for index, line in enumerate(lines):
                    self.take(path, index, line)
                return list(self.log.events)
        return None

    async def look(self, terminal: api.Attachment, *, confirm_paste: bool = False) -> Screen:
        if confirm_paste and isinstance(terminal, api.JoinedScreen):
            self.screen = Screen(*read_screen(await terminal.read_joined(), joined=True))
        else:
            self.screen = Screen(*read_screen(await terminal.read()))
        if self.draft is not None and self.screen.draft:
            self.draft_visible = True
        elif self.draft is not None and self.draft_visible and self.screen.draft == "":
            self.release_draft()
        self.publish(datetime.now(UTC))
        return self.screen

    def release_draft(self) -> None:
        self.draft = None
        self.draft_visible = False

    async def flush(self, terminal: api.Attachment, message: api.WaitingInput) -> bool:
        if self.sent is not None and (self.sent.recorded or self.sent.state == "removed"):
            self.sent = None
        if message.changed is not None and self.screen.draft:
            await message.report_draft()
        if (
            self.draft is not None
            or self.sent is not None
            or self.screen.draft != ""
            or self.screen.working
        ):
            return False
        if self.log.permissions or self.log.questions or self.history[-1].activity == "working":
            return False
        if not await self._prepare_keys(message):
            return False
        self.draft = message
        try:
            await terminal.send(b"\x1b[200~" + message.text.encode() + b"\x1b[201~")
            await anyio.sleep(PASTE_WAIT)
            async with self.place.attach(self.terminal) as fresh:
                await self.look(fresh, confirm_paste=True)
                return await self.submit(fresh)
        except api.InputUncertainError:
            if message.changed is not None:
                self.release_draft()
                self.sent = message
                await message.unconfirmed()
            raise

    async def _prepare_keys(self, message: api.WaitingInput) -> bool:
        if message.changed is None:
            return await message.begin_paste(None)
        boundary = await api.file_boundary(self.place, await self.locate(), self.harness.confirm)
        if boundary is None or not await message.begin_paste(boundary):
            return False
        screen = await api.terminal_snapshot(self.place, self.terminal, self.harness.confirm)
        found = Screen(*read_screen(screen))
        empty = None if found.draft is None or found.working else found.draft == ""
        return await message.before_first_key(empty=empty)

    async def submit(self, terminal: api.Attachment) -> bool:
        draft, message = self.screen.draft, self.draft
        if (
            message is None
            or not draft
            or self.screen.working
            or self.log.working
            or self.log.permissions
            or self.log.questions
        ):
            return False
        if draft != message.text or COMPACT_PASTE.search(draft):
            return False
        self.release_draft()
        self.sent = message
        try:
            await terminal.send(b"\r")
        except api.InputUncertainError:
            await message.unconfirmed()
            raise
        message.state = "accepted"
        if message.ambiguous:
            self.sent = None
        return True

    async def items[T](self, items: list[T], index: int) -> AsyncIterator[T]:
        while True:
            while index < len(items):
                yield items[index]
                index += 1
            if self.ended:
                return
            await self.changed.wait()

    async def state(self) -> AgentState:
        return self.history[-1]

    def states(self) -> AsyncIterator[AgentState]:
        return self.items(self.history, len(self.history) - 1)

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        if after is not None and after not in self.log.ids:
            raise ValueError(f"there is no event {after} in this conversation")
        return self.items(self.log.events, 0 if after is None else self.log.ids[after] + 1)

    async def usage(self) -> list[Usage]:
        return list(self.log.replies.values())

    async def conversation(self) -> str:
        return self.conversation_id

    async def send(self, text: str) -> api.Delivery:
        return await self.try_input(api.WaitingInput(text)) or "queued"

    def check_chat_input(self, text: str) -> str:
        text = CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
        if not text.strip() or text.lstrip().startswith(("/", "!")) or text.strip() == "$":
            raise api.HarnessError("Use the Copilot terminal for commands.")
        return text

    async def try_input(self, message: api.WaitingInput) -> api.Delivery | None:
        async with self.typing:
            if self.ended:
                raise api.SessionEndedError("GitHub Copilot has ended")
            message.text = self.check_chat_input(message.text)
            with suppress(api.PlaceError):
                async with self.place.attach(self.terminal) as terminal:
                    await self.look(terminal)
                    if await self.flush(terminal, message):
                        return "delivered"
            if message.state == "starting":
                reason = "Review or clear the unconfirmed Copilot draft in its terminal."
                if message.changed is None:
                    raise api.HarnessError(reason)
                self.release_draft()
                self.sent = message
                await message.unconfirmed()
                raise api.InputUncertainError(reason)
            return None

    async def stop(self) -> None:
        try:
            async with self.typing:
                if not self.ended:
                    async with self.place.attach(self.terminal) as terminal:
                        await self.stop_in(terminal)
        except api.PlaceError as failure:
            raise unconfirmed() from failure

    async def stop_in(self, terminal: api.Attachment) -> None:
        screen = await self.look(terminal)
        if screen.tool_permission or self.log.permissions:
            if not screen.tool_permission or len(self.log.permissions) != 1:
                raise unconfirmed()
            (request,) = self.log.permissions
            await self.interrupt(terminal, CANCEL, request)
        elif screen.working and screen.draft == "" and self.log.working:
            await self.interrupt(terminal, STOP, self.log.turn)
        elif (self.log.working or screen.working) and not screen.waiting:
            raise unconfirmed()

    async def interrupt(self, terminal: api.Attachment, key: bytes, id: str) -> None:
        if not id or id in self.attempted:
            raise unconfirmed()
        turn = self.log.turn
        if not turn or self.log.abort == turn:
            raise unconfirmed()
        self.attempted.add(id)
        await terminal.send(key)
        with anyio.move_on_after(self.harness.confirm):
            while not self.ended and not self.confirmed(key, id, turn):
                await self.changed.wait()
        if not self.confirmed(key, id, turn):
            raise unconfirmed()

    def confirmed(self, key: bytes, id: str, turn: str) -> bool:
        return self.log.abort == turn and (key != CANCEL or id in self.log.cancelled)

    async def end(self) -> None:
        if not self.ended:
            with suppress(api.TerminalNotFoundError):
                await self.place.end(self.terminal)
            with anyio.move_on_after(self.harness.confirm):
                while not self.ended:
                    await self.changed.wait()
            if not self.ended:
                raise api.HarnessError("GitHub Copilot's terminal end could not be confirmed")


def unconfirmed() -> api.RpcError:
    reason = "GitHub Copilot did not confirm the interruption. Check its terminal."
    return api.RpcError(-32004, "Refused", {"reason": reason})


def setup(plugin: api.Plugin) -> None:
    harness = Copilot()
    environment = {name: value for name, value in os.environ.items() if name != "GH_TOKEN"}

    def read_catalog() -> None:
        harness.models = asyncio.run(NATIVE["read_models"](environment))

    threading.Thread(target=read_catalog, name="copilot-models", daemon=True).start()
    plugin.contribute(api.HARNESSES, harness)

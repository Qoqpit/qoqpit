"""Copilot's terminal, session events and model catalog. See docs/harnesses.md."""

import os
import re
import runpy
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import NamedTuple, Protocol, cast
from uuid import UUID, uuid4

import anyio

import qoqpit.plugin_api as api
from qoqpit.plugin_api import AgentState, ConversationEvent, Usage, WaitingFor

WRAPPER = Path(__file__).with_name("launch.py").read_bytes()
NATIVE = runpy.run_path(str(Path(__file__).with_name("native.py")))
CHOICES = runpy.run_path(str(Path(__file__).with_name("choices.py")))
START: api.StartChoices = runpy.run_path(str(Path(__file__).with_name("start.py")))["START"]
TRUST = runpy.run_path(str(Path(__file__).with_name("workspace_trust.py")))["DIALOG"]
APPROVALS = runpy.run_path(str(Path(__file__).with_name("approvals.py")))
SKILLS = runpy.run_path(str(Path(__file__).with_name("commands.py")))["Skills"]
SIDE = runpy.run_path(str(Path(__file__).with_name("side_work.py")))
COMPACT_PASTE = re.compile(r"\[Paste #\d+ - (\d+) lines\]")
COMMAND = re.compile(r"\s*(?:!|/[^/\s]*(?:\s|$))")
"""A shell line or a slash command; a message starting with an attached file's path is neither."""
ROW_MARGIN = 5
"""Copilot's input rows hold the terminal's width less five columns."""
STOP, CANCEL = b"\x03", b"\x1b"
WRAPPER_COMMAND = ("python3", "-I")
PASTE_WAIT = 0.3


class Screen(NamedTuple):
    draft: str | None = None
    working: bool = False
    waiting: WaitingFor | None = None
    tool_permission: bool = False


SCREEN = runpy.run_path(str(Path(__file__).with_name("screen.py")))
Read = tuple[str | None, bool, WaitingFor | None, bool]
read_screen = cast("Callable[..., Read]", SCREEN["screen_of"])
typed_draft = cast("Callable[[str, bytes], str]", SCREEN["typed_draft"])
box_rows = cast("Callable[[int], int]", SCREEN["box_rows"])
shows_end = cast("Callable[[str, str, int, int], bool]", SCREEN["shows_end"])
same_end = cast("Callable[[str, str], bool]", SCREEN["same_end"])
reason_of = cast("Callable[..., str | None]", SCREEN["reason_of"])


class EventLog(Protocol):
    seen: set[str]
    replies: dict[str, Usage]
    turn: str
    last: str
    abort: str
    working: bool
    permissions: dict[str, tuple[str, str]]
    titles: dict[str, tuple[str, str]]
    cancelled: set[str]
    questions: set[str]

    def take(self, raw: bytes) -> datetime | None: ...

    async def context(self) -> api.Context | None: ...

    async def finished(
        self, change: api.Change, typed: api.ChangeOutcome, ended: Callable[[], bool]
    ) -> api.ChangeOutcome: ...


EVENTS = runpy.run_path(str(Path(__file__).with_name("events.py")))
Log: Callable[[Callable[[ConversationEvent], None]], EventLog] = EVENTS["Log"]


@dataclass
class Copilot(api.NativeFileHistory):
    native_layout = api.NativeFileLayout(
        "COPILOT_HOME",
        ".copilot",
        "session-state/{id}/events.jsonl",
        ("session-state/{id}/workspace.yaml", "session-state/{id}/checkpoints/*.md"),
        ("session-state/{id}", "session-state/.{id}.copying"),
    )
    models: tuple[api.Model, ...] = ()
    poll: float = 0.5
    confirm: float = 5
    pace: object = field(default_factory=APPROVALS["Pace"])
    approving: Callable[[api.Running], bool] = lambda running: not running.side_chat
    """Whether Qoqpit approves Copilot's requests in a session (`approvals.py`)."""
    id: str = "copilot"
    name: str = "GitHub Copilot"
    mark = "mark.svg"
    check_setup = runpy.run_path(str(Path(__file__).with_name("setup_check.py")))["check_setup"]
    copy = runpy.run_path(str(Path(__file__).with_name("conversation_copy.py")))["copy"]

    @property
    def capabilities(self) -> api.Capabilities:
        native = cast("api.Capabilities", NATIVE["capabilities"](self.models))
        endpoint = api.Endpoint(provider="github", key="COPILOT_GITHUB_TOKEN")
        return replace(native, changes=CHOICES["CHANGES"], start=START, endpoint=endpoint)

    async def launch(self, request: api.LaunchRequest, place: api.Place) -> api.Launch:
        known = {None, *(model.id for model in self.models)}
        if request.source is None and request.model not in known:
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
        options = [*source.options, f"{fixed_id}={conversation}"]
        command = [*WRAPPER_COMMAND, f"{folder}/launch.py", conversation, *options]
        if request.instructions:
            command += ["--add-dir", folder, "--agent", agent]
        command += START.options(api.Start.of(request))
        return api.Launch(
            command, request.folder, {**source.environment, **source.secrets}, conversation
        )

    @asynccontextmanager
    async def open(self, running: api.Running, place: api.Place) -> AsyncIterator["Session"]:
        session = Session(running, place, self)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(session.follow)
            tasks.start_soon(session.watch)
            tasks.start_soon(session.skills.keep)
            tasks.start_soon(session.approvals.run, lambda: session.ended)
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
        self.history, self.reader = api.HarnessHistory(), api.JsonlReader(place)
        self.history.publish("idle", datetime.now(UTC))
        self.log = Log(self.add)
        self.context, self.screen = self.log.context, Screen()
        self.side_take, self.side_work = SIDE["reading"]()
        self.skills = SKILLS(place, launch.folder, lambda: self.path)
        self.commands = self.skills.commands
        self.screen_ready = self.composed = False
        self.trust = api.WorkspaceTrust(running, place, TRUST) if running.trust_workspace else None
        self.trust_reason: str | None = None
        self.pid: int | None = None
        self.typing, self.following = anyio.Lock(), anyio.CancelScope()
        approvals = APPROVALS["Approvals"](place, terminal, launch.conversation, self.log)
        approvals.history, approvals.pace = self.history, harness.pace
        approvals.typing, approvals.allowed = self.typing, lambda: harness.approving(running)
        self.approvals = approvals
        self.ended = self.draft_visible = False
        self.draft: api.WaitingInput | None = None
        self.sent: api.WaitingInput | None = None
        self.input = api.InputConfirmation()
        self.attempted: set[str] = set()

    def publish(self, at: datetime) -> None:
        reason = None if self.composed else self.trust_reason
        waiting = "permission" if reason else self.screen.waiting
        if self.log.permissions:
            waiting = "permission"
        elif self.log.questions:
            waiting = "question"
        titles = {} if self.approvals.allowed() else self.log.titles
        reason = reason or reason_of(waiting, self.place.name, self.log.permissions, titles)
        if self.ended:
            self.history.publish("ended", at)
        elif waiting:
            self.history.publish("waiting", at, waiting, reason=reason)
        elif self.log.working:
            self.history.publish("working", at)
        elif api.asks(self.log.last):
            self.history.publish("waiting", at, "question")
        else:
            self.history.publish("idle", at)

    async def locate(self) -> str | None:
        if self.path is None:
            with suppress(FileNotFoundError):
                value = (await self.place.read_file(self.metadata)).decode()
                if PurePosixPath(value).is_absolute():
                    self.path = value
        return self.path

    def take(self, path: str, _index: int, line: api.FileLine) -> None:
        self.input.read(path, line.data, offset=line.offset)
        self.side_take(line.data)
        if (at := self.log.take(line.data)) is not None:
            self.publish(at)

    def add(self, event: ConversationEvent) -> None:
        if event.kind == "person":
            event = replace(event, position=self.input.record)
            text = event.text.strip()
            if self.matches(self.sent, text):
                self.sent = None
            elif self.matches(self.draft, text):
                self.release_draft()
        self.history.add(event)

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
                        await self.reader.follow(path, self.take)
                await anyio.sleep(self.harness.poll)

    async def watch(self) -> None:
        while not self.ended:
            with suppress(api.PlaceError):
                terminals = await self.place.terminals()
                info = next((t for t in terminals if t.name == self.terminal and t.alive), None)
                if info is None:
                    self.following.cancel()
                    await self.input_history()
                    self.ended = True
                    self.publish(datetime.now(UTC))
                    return
                self.pid = info.pid
                if self.screen_needed():
                    async with self.typing:
                        await self.consent()
                        async with self.place.attach(self.terminal) as terminal:
                            await self.look(terminal)
            await anyio.sleep(self.harness.poll)

    async def consent(self) -> None:
        """Answer Copilot's question whether to trust the folder, once, on a consented start;
        the reason it is left to the person, if so, is shown while it waits."""
        if self.trust is not None and not self.composed and self.pid is not None:
            answer = self.trust.look(self.terminal, self.pid, lambda: not self.composed)
            self.trust_reason = await answer

    def screen_needed(self) -> bool:
        return (
            not self.screen_ready
            or self.screen.waiting is not None
            or self.draft is not None
            or self.sent is not None
            or bool(self.log.permissions or self.log.questions)
        )

    async def input_history(self) -> list[ConversationEvent] | None:
        if (path := await self.locate()) is not None and await self.reader.drain(path, self.take):
            return self.history.snapshot()
        return None

    async def look(self, terminal: api.Attachment, *, confirm_paste: bool = False) -> Screen:
        if confirm_paste and isinstance(terminal, api.JoinedScreen):
            plain = await terminal.read()
            self.screen = Screen(*read_screen(await terminal.read_joined(), joined=True))
            if self.screen.draft is not None:
                self.screen = self.screen._replace(draft=typed_draft(self.screen.draft, plain))
        else:
            self.screen = Screen(*read_screen(await terminal.read()))
        if self.log.seen and self.screen.draft is not None and not self.screen.working:
            self.screen_ready = True
        self.composed = self.composed or self.screen.draft is not None
        if self.draft is not None and self.screen.draft:
            self.draft_visible = True
        elif self.draft is not None and self.draft_visible and self.screen.draft == "":
            self.release_draft()
        self.publish(datetime.now(UTC))
        if self.screen.waiting == "login" and self.sent is not None:
            with suppress(OSError):
                await self.sent.not_taken()
            self.sent = None
        return self.screen

    def release_draft(self) -> None:
        self.draft = None
        self.draft_visible = False

    async def _composer(self, terminal: api.Attachment, expected: str | None) -> str | None:
        screen = await self.look(terminal, confirm_paste=expected is not None)
        if screen.working or screen.waiting or self.log.permissions or self.log.questions:
            return None
        working = (
            self.log.working if expected is not None else self.history.state.activity == "working"
        )
        if working:
            return None
        if expected is None or not screen.draft:
            return screen.draft
        if summary := COMPACT_PASTE.fullmatch(screen.draft):
            return expected if expected.count("\n") + 1 == int(summary[1]) else screen.draft
        # Rows before the last may keep spaces Copilot wrote over a longer, earlier draft.
        room = (await self._room())[0] if screen.draft.endswith("\n") else None
        shown = api.wrapped_rows_match(screen.draft, expected, padded=True, room=room)
        if not shown:
            # A box at its full height shows only the end of a taller draft.
            room, rows = await self._room()
            shown = room is not None and shows_end(screen.draft, expected, room, rows)
        return expected if shown and same_end(screen.draft, expected) else screen.draft

    async def _room(self) -> tuple[int | None, int]:
        """The columns each row of the input box holds and the rows it shows at most."""
        terminals = await self.place.terminals()
        info = next((info for info in terminals if info.name == self.terminal), None)
        if info is None or not info.width:
            return None, 0
        return info.width - ROW_MARGIN, box_rows(info.height)

    async def _prepare_keys(self, message: api.WaitingInput) -> bool:
        boundary = None
        if message.changed is not None:
            path, confirm = await self.locate(), self.harness.confirm
            boundary = await api.file_boundary(self.place, path, confirm)
            if boundary is None:
                return False
        if not await message.begin_paste(boundary):
            return False
        self.draft = message
        return True

    async def _type_message(self, message: api.WaitingInput) -> api.Delivery | None:
        terminal = api.TerminalTyping(
            self.place, self.terminal, self._composer, self.harness.confirm
        )
        typing = api.TypingText(message.text, PASTE_WAIT)
        try:
            sent = await terminal.type(message, typing, self._prepare_keys)
        except api.DraftUnconfirmedError as failure:
            reason = "Review or clear the unconfirmed Copilot draft in its terminal."
            if message.changed is None:
                raise api.HarnessError(reason) from failure
            self.release_draft()
            self.sent = message
            raise api.InputUncertainError(reason) from failure
        except api.InputUncertainError:
            self.release_draft()
            self.sent = message
            raise
        if self.draft is message:
            self.release_draft()
            if sent and not message.ambiguous:
                self.sent = message
        return "delivered" if sent else None

    async def state(self) -> AgentState:
        return self.history.state

    def states(self) -> AsyncIterator[AgentState]:
        return self.history.states(lambda: self.ended)

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        return self.history.events(after, lambda: self.ended)

    async def usage(self) -> list[Usage]:
        return list(self.log.replies.values())

    async def conversation(self) -> str:
        return self.conversation_id

    async def send(self, text: str) -> api.Delivery:
        return await self.try_input(api.WaitingInput(text)) or "queued"

    def check_chat_input(self, text: str) -> str:
        text = api.typed_text(text)
        if not text.strip() or COMMAND.match(text) or text.strip() == "$":
            raise api.HarnessError("Use the Copilot terminal for commands.")
        return text

    async def try_input(self, message: api.WaitingInput) -> api.Delivery | None:
        async with self.typing:
            if self.ended:
                raise api.SessionEndedError("GitHub Copilot has ended")
            message.text = self.check_chat_input(message.text)
            if self.draft is not None:
                with suppress(api.PlaceError):
                    async with self.place.attach(self.terminal) as terminal:
                        await self.look(terminal)
            if self.sent is not None and (self.sent.recorded or self.sent.state == "removed"):
                self.sent = None
            if self.draft is not None or self.sent is not None:
                return None
            with suppress(api.PlaceError):
                return await self._type_message(message)
            return None

    async def change(self, change: api.Change) -> api.ChangeOutcome:
        async with self.typing:
            making = "compact" if change.kind == "compaction" else "change"
            outcome: api.ChangeOutcome = await CHOICES[making](self, change)
        return await self.log.finished(change, outcome, lambda: self.ended)

    async def stop(self) -> None:
        try:
            async with self.typing:
                if not self.ended:
                    async with self.place.attach(self.terminal) as terminal:
                        await self.stop_in(terminal)
        except api.PlaceError as failure:
            raise stop_refused() from failure

    async def stop_in(self, terminal: api.Attachment) -> None:
        screen = await self.look(terminal)
        if self.log.permissions and not screen.tool_permission:
            if self.attempted.isdisjoint(self.log.permissions):
                raise stop_refused(
                    "No key was sent. Press Stop again when Copilot shows the permission prompt "
                    "for this request."
                )
            raise stop_refused()
        if screen.tool_permission:
            if len(self.log.permissions) != 1:
                raise stop_refused()
            (request,) = self.log.permissions
            await self.interrupt(terminal, CANCEL, request)
        elif screen.working and screen.draft == "" and self.log.working:
            await self.interrupt(terminal, STOP, self.log.turn)
        elif (self.log.working or screen.working) and not screen.waiting:
            raise stop_refused()

    async def interrupt(self, terminal: api.Attachment, key: bytes, id: str) -> None:
        if not id or id in self.attempted:
            raise stop_refused()
        turn = self.log.turn
        if not turn or self.log.abort == turn:
            raise stop_refused()
        self.attempted.add(id)
        await terminal.send(key)
        with anyio.move_on_after(self.harness.confirm):
            while not self.ended and not self.confirmed(key, id, turn):
                await self.history.wait()
        if not self.confirmed(key, id, turn):
            raise stop_refused()

    def confirmed(self, key: bytes, id: str, turn: str) -> bool:
        return self.log.abort == turn and (key != CANCEL or id in self.log.cancelled)

    async def end(self) -> None:
        if not self.ended:
            with suppress(api.TerminalNotFoundError):
                await self.place.end(self.terminal)
            with anyio.move_on_after(self.harness.confirm):
                while not self.ended:
                    await self.history.wait()
            if not self.ended:
                raise api.HarnessError("GitHub Copilot's terminal end could not be confirmed")


STOP_REFUSED = "GitHub Copilot did not confirm the interruption. Check its terminal."


def stop_refused(reason: str = STOP_REFUSED) -> api.RpcError:
    return api.RpcError(-32004, "Refused", {"reason": reason})


def setup(plugin: api.Plugin) -> None:
    harness = Copilot(approving=APPROVALS["approving"](plugin))
    environment = {name: value for name, value in os.environ.items() if name != "GH_TOKEN"}

    async def read_catalog() -> None:
        harness.models = await NATIVE["read_models"](environment)

    plugin.run(read_catalog)
    plugin.contribute(api.HARNESSES, harness)

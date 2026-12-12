"""Claude Code in a terminal: hooks record state and name the transcript. See docs/harnesses.md."""

import json
import runpy
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, cast
from uuid import UUID, uuid5

import anyio
from anyio.abc import TaskGroup

import qoqpit.plugin_api as api
from qoqpit.plugin_api import Activity, AgentState, ConversationEvent, Place, Usage, WaitingFor

NAMESPACE = UUID("0f8b4c52-9d7e-4a43-8a8e-5be1a4f0c1d7")
FILES = runpy.run_path(str(Path(__file__).with_name("launch_files.py")))
SETTINGS, STATE = FILES["SETTINGS"], FILES["STATE"]
HOOK_SOURCES: dict[str, bytes] = FILES["HOOK_SOURCES"]
settings: Callable[[str, str | None], bytes] = FILES["settings"]
read: Callable[[Place, str], Awaitable[bytes]] = FILES["read"]
reference_of: Callable[[Place, str | None], Awaitable[str | None]] = FILES["reference_of"]
State = tuple[Activity, WaitingFor | None]
Events = AsyncIterator[ConversationEvent]
KNOWN = (("idle", None), ("working", None), ("waiting", "question"), ("waiting", "permission"))
USAGE = runpy.run_path(str(Path(__file__).with_name("accounting.py")))
main_reply: Callable[[dict[str, Usage], dict[str, Any], datetime], None] = USAGE["main_reply"]
collect: Callable[..., Callable[[set[str]], Awaitable[list[Usage]]]] = USAGE["collector"]
STOP, EXIT = b"\x1b", "/exit"
ASKS_IN_TERMINAL = "Claude Code asks a question in its terminal; end the terminal"
LOGIN = runpy.run_path(str(Path(__file__).with_name("login.py")))["LOGIN"]
MODELS = runpy.run_path(str(Path(__file__).with_name("models.py")))["MODELS"]
START: api.StartChoices = runpy.run_path(str(Path(__file__).with_name("start.py")))["START"]
ONE_SHOT = runpy.run_path(str(Path(__file__).with_name("one_shot.py")))["ONE_SHOT"]
CHOICES = runpy.run_path(str(Path(__file__).with_name("choices.py")))
CONTEXT = runpy.run_path(str(Path(__file__).with_name("context.py")))
COMMANDS = runpy.run_path(str(Path(__file__).with_name("commands.py")))
SIDE = runpy.run_path(str(Path(__file__).with_name("side_work.py")))
TEXT = runpy.run_path(str(Path(__file__).with_name("text.py")))
WHY = runpy.run_path(str(Path(__file__).with_name("input_why.py")))
why: Callable[[Any, str | None], api.Delivery | None] = WHY["report"]
person_text: Callable[[str], str] = TEXT["person_text"]
question_on: Callable[[bytes], WaitingFor | None] = TEXT["question_on"]
box_text: Callable[[bytes], str | None] = TEXT["box_text"]
WORKSPACE = runpy.run_path(str(Path(__file__).with_name("workspace_trust.py")))["DIALOG"]
BYPASS = runpy.run_path(str(Path(__file__).with_name("bypass.py")))["bypass_for"]
composer: Callable[[api.Attachment, str | None], Awaitable[str | None]] = TEXT["composer"]
box_drawn: Callable[[Place, str, datetime, "Timing"], Awaitable[None]] = TEXT["box_drawn"]
MOVES: tuple[str, ...] = TEXT["MOVES"]
followed: Callable[[bytes], bytes] = TEXT["followed"]
parse: Callable[[bytes], dict[str, Any]] = TEXT["parse"]
moment: Callable[[object], datetime] = TEXT["moment"]
blocks: Callable[[object], list[dict[str, Any]]] = TEXT["blocks"]
Parts = tuple[list[dict[str, Any]], list[str], bool]
user_content: Callable[[object], Parts] = TEXT["user_content"]
user_notice: Callable[[dict[str, Any]], str | None] = TEXT["user_notice"]
queued_prompt: Callable[[object], tuple[list[str], str | None]] = TEXT["queued_prompt"]
prompt_text: Callable[[list[str]], str] = TEXT["prompt_text"]
enqueued: Callable[..., ConversationEvent | None] = TEXT["enqueued"]
QUESTIONS = runpy.run_path(str(Path(__file__).with_name("questions.py")))
question_reader: Callable[[Any], Callable[[bytes], api.Found | None]] = QUESTIONS["reader"]
user_events: Callable[..., Iterator[ConversationEvent]] = TEXT["user_events"]
command_rejection: Callable[..., ConversationEvent | None] = TEXT["command_rejection"]
with_arguments: Callable[..., ConversationEvent | None] = TEXT["with_arguments"]
signed_out: Callable[..., bool] = TEXT["signed_out"]
SIGNED_OUT: str = TEXT["SIGNED_OUT"]
CAPABILITIES_OF = runpy.run_path(str(Path(__file__).with_name("capabilities.py")))["capabilities"]
CAPABILITIES: api.Capabilities = CAPABILITIES_OF(LOGIN, MODELS, CHOICES["CHANGES"], ONE_SHOT, START)
ARGUMENT_WAIT = 0.3  # Claude Code can append the argument warning in a separate write.
REFERENCE = "Your reference material is in {}; read files there when you need them."


@dataclass(frozen=True)
class Timing:
    """Waits in seconds. The poll interval and screen read timeout are independent."""

    check: float = 1.0
    read_timeout: float = 1.0
    quiet: float = 5.0
    start: float = 5.0
    settle: float = 1.0
    paste: float = 0.3
    end: float = 10.0


@dataclass
class ClaudeCode(api.NativeFileHistory):
    native_layout = api.NativeFileLayout("CLAUDE_CONFIG_DIR", ".claude", "projects/*/{id}.jsonl")
    timing: Timing = field(default_factory=Timing)
    id: str = "claude-code"
    name: str = "Claude Code"
    mark = "mark.svg"
    capabilities: api.Capabilities = CAPABILITIES
    folders: dict[tuple[str, str], str] = field(default_factory=dict)
    check_setup = runpy.run_path(str(Path(__file__).with_name("setup_check.py")))["check_setup"]
    copy = runpy.run_path(str(Path(__file__).with_name("conversation_copy.py")))["copy"]
    copies_in_original_folder: bool = True

    async def launch(self, request: api.LaunchRequest, place: Place) -> api.Launch:
        try:
            conversation = str(UUID(request.resume or str(uuid5(NAMESPACE, request.session))))
        except ValueError:
            raise ValueError(f"Claude Code cannot resume {request.resume!r}") from None
        reference = await reference_of(place, request.kind_folder)
        earlier = self.folders.get((place.id, request.session))
        kept = b"" if earlier is None else followed(await read(place, f"{earlier}/{STATE}"))
        folder = await place.prepare(request.session, {STATE: kept})
        files = {**HOOK_SOURCES, SETTINGS: settings(folder, reference), STATE: kept}
        folder = await place.prepare(request.session, files)
        self.folders[place.id, request.session] = folder
        start = "--session-id" if request.resume is None else "--resume"
        command = ["claude", start, conversation, "--settings", f"{folder}/{SETTINGS}"]
        needs = request.source or api.SourceLaunch()
        command[1:1] = needs.options
        command += START.options(api.Start.of(request))
        instructions = request.instructions or ""
        if reference is not None:
            instructions += "\n\n" + REFERENCE.format(reference)
        if instructions.strip():
            command += ["--append-system-prompt", instructions.strip()]
        environment = {**needs.environment, **needs.secrets}
        return api.Launch(command, request.folder, environment, conversation=conversation)

    @asynccontextmanager
    async def open(self, running: api.Running, place: Place) -> AsyncIterator["ClaudeSession"]:
        session = ClaudeSession(place, running, self.timing)
        async with anyio.create_task_group() as tasks:
            await session.begin(tasks)
            try:
                yield session
            finally:
                tasks.cancel_scope.cancel()


class ClaudeSession(api.ScreenQuestions):
    background_usage_interval = 2.0

    def __init__(self, place: Place, running: api.Running, timing: Timing) -> None:
        command = list(running.launch.command)
        if running.terminal is None or "--settings" not in command:
            raise api.HarnessError("this is not a session the claude-code plugin launched")
        self.place, self.terminal, self.timing = place, running.terminal, timing
        self.terminal_input = running.terminal_input
        launched = PurePosixPath(command[command.index("--settings") + 1]).parent
        self.state_file, self.conversation_id = f"{launched}/{STATE}", running.launch.conversation
        self.transcript: str | None = None
        self.replies: dict[str, Usage] = {}
        self.transcripts, self.collect_usage = set[str](), collect(place, self.replies)
        self.history = api.HarnessHistory(question_reader(self))
        self.reader = api.JsonlReader(place)
        self.base: State = ("idle", None)
        self.screen: WaitingFor | None = None
        self.screen_reason: str | None = None
        self.bypass, trusting = BYPASS(running), running.trust_workspace
        self.starting = trusting or self.bypass.asks
        self.trust = api.WorkspaceTrust(running, place, WORKSPACE) if trusting else None
        self.started: datetime | None = None
        self.asking = self.prompted = self.ended = self.finished = False
        self.signed_out = False  # Its transcript says it is not signed in (`signed_out`).
        self.reported = datetime.min.replace(tzinfo=UTC)
        """When the hooks last reported a state."""
        self.input = api.InputConfirmation()
        self.rejection: ConversationEvent | None = None
        self.rejection_since = self.check_menu_until = 0.0
        self.sending, self.typing = anyio.Lock(), anyio.Lock()
        self.following, self.driving = anyio.CancelScope(), CHOICES["Driving"]()
        self.change = lambda change: CHOICES["change"](self, change)
        self.measure = CONTEXT["Measure"](place, running.terminal, str(launched))
        self.context = lambda: self.measure.context(self.replies)
        self.read_skills, self.commands = COMMANDS["listing"]()
        self.side_take, self.side_hook, self.side_work = SIDE["reading"]()

    async def begin(self, tasks: TaskGroup) -> None:
        self.tasks = tasks
        await self.reader.drain(self.state_file, self._take_hook)
        await self.input_history()
        self.check_menu_until = anyio.current_time() + self.timing.quiet
        if self.starting:
            self._publish(datetime.now(UTC))
        self.history.start(datetime.now(UTC))
        tasks.start_soon(self.reader.follow, self.state_file, self._take_hook)
        tasks.start_soon(self._follow_transcripts)
        tasks.start_soon(self._check)

    def _publish(self, at: datetime) -> None:
        activity, waiting = ("ended", None) if self.ended else self.base
        if (self.screen or self.signed_out) and not self.ended:
            activity, waiting = "waiting", self.screen or "login"
        if self.starting and activity == "idle":
            activity = "starting"
        why = SIGNED_OUT.format(place=self.place.name) if waiting == "login" else self.screen_reason
        self.history.publish(activity, at, waiting, reason=why if waiting else None)

    def _set(self, state: State, at: datetime, *, asking: bool) -> None:
        self.base, self.asking = state, asking
        if not asking:
            self.history.asked.see(None)
        self._publish(at)

    def _later(self, activity: Activity, at: datetime) -> None:
        """A state the transcript shows, unless the hooks reported one since."""
        if at > self.reported and not self.ended:
            self._set((activity, None), at, asking=False)

    def _take_hook(self, _path: str, _index: int, record: api.FileLine) -> None:
        line = parse(record.data)
        at, event, path = moment(line.get("at")), line.get("event"), line.get("transcript")
        self.side_hook(line, at)
        if isinstance(path, str) and (event in MOVES or self.transcript is None):
            self._move(path, line.get("conversation"), afresh=line.get("source") != "compact")
        self.reported = max(self.reported, at) if event in MOVES else self.reported
        self.started = at if event == "SessionStart" else self.started
        self.prompted = self.prompted or event == "UserPromptSubmit"
        self.starting = self.starting and not self.prompted
        state = tuple(line.get("state") or ())
        if state == ("ended", None):
            self._end(at)
        elif state in KNOWN and not self.ended:
            self.reported = max(self.reported, at)
            self._set(cast("State", state), at, asking=state[0] == "waiting" and event != "Stop")

    def _move(self, path: str, conversation: object, *, afresh: bool = False) -> None:
        """Follow the transcript the hooks name, as Claude Code begins another on `/clear`, its
        box empty unless it only compacted: a paste it showed otherwise is typed again."""
        if path != self.transcript:
            if afresh and self.transcript is not None:
                self.tasks.start_soon(self.input.afresh)
            self._flush_rejection()
            self.transcript = path
            self.transcripts.add(path)
            if isinstance(conversation, str):
                self.conversation_id = conversation
            self.following.cancel()
            self.history.wake()

    async def _follow_transcripts(self) -> None:
        while not self.ended:
            if (path := self.transcript) is None:
                await self.history.wait()
                continue
            with anyio.CancelScope() as self.following:
                await self.reader.follow(path, self._take)

    def _take(self, path: str, _index: int, line: api.FileLine) -> None:
        self.input.read(path, line.data, offset=line.offset)
        entry = parse(line.data)
        self.measure.take(entry, at := moment(entry.get("timestamp")))
        self.side_take(entry, at)
        self.read_skills(entry)
        if self._flush_rejection(entry):
            return
        if outcome := command_rejection(entry, self.conversation_id, self.input.record):
            self.rejection, self.rejection_since = outcome, anyio.current_time()
        else:
            self._entry(entry)
        self.history.wake()

    def _flush_rejection(self, entry: dict[str, Any] | None = None) -> bool:
        if (event := self.rejection) is None:
            return False
        self.rejection = None
        joined = with_arguments(event, entry, self.conversation_id) if entry else None
        self._add(joined or event)
        self.history.wake()
        return joined is not None

    def _entry(self, entry: dict[str, Any]) -> None:
        if (out := signed_out(entry, before=self.signed_out)) != self.signed_out:
            self.signed_out = out
            self._publish(moment(entry.get("timestamp")))
        message, uuid = entry.get("message"), entry.get("uuid")
        if (event := enqueued(entry, self.input.record, NAMESPACE)) is not None:
            self._add(event)
        if entry.get("isSidechain") or not isinstance(uuid, str):
            return
        at, attachment = moment(entry.get("timestamp")), entry.get("attachment")
        match entry.get("type"):
            case "assistant" if isinstance(message, dict):
                main_reply(self.replies, entry, at)
                self._reply(uuid, message, at)
            case "user" if isinstance(message, dict):
                if notice := user_notice(entry):
                    self._add(ConversationEvent(uuid, "notice", at, notice))
                elif not (entry.get("isMeta") or entry.get("isCompactSummary")):
                    self._user(uuid, message.get("content"), at)
            case "attachment":
                words, notice = queued_prompt(attachment)
                if notice is not None:
                    self._add(ConversationEvent(uuid, "notice", at, notice))
                else:
                    self._person(uuid, words, at)

    def _add(self, event: ConversationEvent) -> None:
        if self.history.add(event) and event.kind in ("person", "input-accepted", "command-result"):
            self.input.observe(event.text)

    def _reply(self, uuid: str, message: dict[str, Any], at: datetime) -> None:
        if not isinstance(reply := message.get("id"), str):
            return
        for index, block in enumerate(blocks(message.get("content"))):
            id = f"{uuid}:{index}"
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                self._add(ConversationEvent(id, "assistant", at, block["text"], reply=reply))
            elif block.get("type") == "tool_use":
                text = json.dumps(block.get("input", {}), ensure_ascii=False)
                tool, call = block.get("name"), block.get("id")
                self._add(ConversationEvent(id, "tool-call", at, text, reply, tool, call))
        self._later("working", at)

    def _user(self, uuid: str, content: object, at: datetime) -> None:
        parts, words, interrupted = user_content(content)
        if interrupted:
            self._later("idle", at)
            return
        for event in user_events(uuid, parts, words, at, self.input.record):
            self._add(event)
            self._later("working", at)

    def _person(self, uuid: str, words: list[str], at: datetime) -> None:
        if text := prompt_text(words):
            self._add(ConversationEvent(uuid, "person", at, text, position=self.input.record))
            self._later("working", at)

    def _end(self, at: datetime) -> None:
        if not self.ended:
            self.ended = True
            self._publish(at)
            self.tasks.start_soon(self._drain)

    async def _drain(self) -> None:
        """Take the rest of the transcript, then end the events."""
        self.following.cancel()
        await self.input_history()
        self._flush_rejection()
        self.finished = True
        self.history.wake()

    async def input_history(self) -> list[ConversationEvent] | None:
        if (path := self.transcript) is not None and await self.reader.drain(path, self._take):
            if self._rejection_ready():
                self._flush_rejection()
            return self.history.snapshot()
        return None

    def _rejection_ready(self) -> bool:
        waited = anyio.current_time() - self.rejection_since >= ARGUMENT_WAIT
        return self.rejection is not None and waited

    async def _check(self) -> None:
        while not self.ended:
            with suppress(api.PlaceError):
                terminals = await self.place.terminals()
                info = next((info for info in terminals if info.name == self.terminal), None)
                if info is None or not info.alive:
                    self._end(datetime.now(UTC))
                    return
                if self._rejection_ready():
                    await self.input_history()
                menu = anyio.current_time() < self.check_menu_until
                if not self.prompted or self.screen or self.asking or menu:
                    await self._look(info.pid)
                await self._quiet(info.pid)
            await anyio.sleep(self.timing.check)

    async def _look(self, pid: int | None = None) -> None:
        screen, mark = b"", self.driving.mark()
        reason = None
        with anyio.move_on_after(self.timing.read_timeout):
            async with self.place.attach(self.terminal) as attachment:
                screen = await attachment.read()
            await self.bypass.answer(self.place, self.terminal, screen)
        if self.trust is not None and self.started is None and pid is not None:
            reason = await self.trust.look(self.terminal, pid, lambda: self.started is None)
        if (not screen and reason is None) or not self.driving.free(mark):
            return
        self.history.look(screen)
        question: WaitingFor | None = "permission" if reason is not None else question_on(screen)
        ready = self.starting and self.started is not None and box_text(screen) is not None
        if ready or (question, reason) != (self.screen, self.screen_reason):
            self.starting = self.starting and not ready
            self.screen, self.screen_reason = question, reason
            self._publish(datetime.now(UTC))

    async def _quiet(self, pid: int | None) -> None:
        """End a working state that no hook ended and that went quiet, as its status says."""
        if self.base != ("working", None) or pid is None or self.transcript is None:
            return
        if datetime.now(UTC) - self.reported < timedelta(seconds=self.timing.quiet):
            return
        status = PurePosixPath(self.transcript).parents[2] / "sessions" / f"{pid}.json"
        if parse(await read(self.place, str(status))).get("status") == "idle":
            self.reported = datetime.now(UTC)
            self._set(("idle", None), self.reported, asking=False)

    async def _typable(self) -> bool:
        """Whether a key typed now goes into the message box rather than answering a
        question: Claude Code has started, draws its box and asks nothing."""
        if self.ended or self.started is None or self.asking:
            return False
        if not self.prompted:
            await box_drawn(self.place, self.terminal, self.started, self.timing)
            await self._look()
        return self.screen is None and not self.starting

    async def _composer(self, client: api.Attachment, expected: str | None) -> str | None:
        draft = await composer(client, expected)
        return None if self.asking or self.ended else draft

    async def _type_message(self, message: api.WaitingInput, *, working: bool) -> bool:
        text, timeout = api.typed_text(message.text), self.timing.read_timeout

        async def prepare(message: api.WaitingInput) -> bool:
            return (
                self.transcript is not None
                and await self.input.begin(self.place, self.transcript, person_text(text), timeout)
                and await self.input.start_paste(message)
            )

        terminal = api.TerminalTyping(
            self.place, self.terminal, self._composer, timeout, self.terminal_input
        )
        typing = api.TypingText(text, self.timing.paste, bracketed="\n" in text or "\t" in text)
        async with self.typing:
            with anyio.CancelScope(shield=True):
                typed = await terminal.type(message, typing, prepare)
        if not working or not typed:
            self.input.finish()
        if typed and text.startswith("/"):
            self.check_menu_until = anyio.current_time() + self.timing.quiet
            with suppress(api.PlaceError, OSError):
                await self._look()
        return typed is True

    async def state(self) -> AgentState:
        return self.history.state

    def states(self) -> AsyncIterator[AgentState]:
        return self.history.states(lambda: self.ended)

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        return self._conversation(self.history.events(after, lambda: self.finished))

    async def _conversation(self, events: Events) -> Events:
        async for event in events:
            if event.kind not in ("input-accepted", "command-result"):
                yield event

    def events_with_input(self) -> AsyncIterator[ConversationEvent]:
        return self.history.events(None, lambda: self.finished)

    async def usage(self) -> list[Usage]:
        return await self.collect_usage(self.transcripts)

    async def conversation(self) -> str | None:
        return self.conversation_id

    async def send(self, text: str) -> api.Delivery:
        return await self.try_input(api.WaitingInput(text)) or "queued"

    async def try_input(self, message: api.WaitingInput) -> api.Delivery | None:
        await self.history.until(lambda: self.started is not None or self.ended, self.timing.start)
        async with self.sending:
            if self.ended:
                raise api.SessionEndedError("Claude Code has ended")
            if not await self.input.confirmed(self.place, self.timing.read_timeout):
                return why(self, WHY["unconfirmed"](self))
            if self.signed_out or not await self._typable():
                return why(self, WHY["unready"](self))
            working = self.history.state.activity == "working"
            typed = await self._type_message(message, working=working)
            if not typed:
                return why(self, "its input box was not empty or not readable")
            return why(self, None) or ("queued" if working else "delivered")

    async def stop(self) -> None:
        if self.history.state.activity == "working":
            async with self.typing, self.place.attach(self.terminal) as terminal:
                await terminal.send(STOP)

    async def end(self) -> None:
        if self.ended:
            return
        await self.stop()
        async with self.sending:
            if not await self.input.confirmed(self.place, self.timing.read_timeout):
                raise api.HarnessError("Confirm the pending input in the Claude Code terminal.")
            if not await self._typable():
                raise api.HarnessError(ASKS_IN_TERMINAL)
            if not await self._type_message(api.WaitingInput(EXIT), working=False):
                raise api.HarnessError("Claude Code's terminal input could not be prepared.")
        await self.history.until(lambda: self.ended, self.timing.end)
        if not self.ended:
            raise api.HarnessError(f"Claude Code did not end within {self.timing.end} seconds")


def setup(plugin: api.Plugin) -> None:
    plugin.contribute(api.HARNESSES, ClaudeCode())

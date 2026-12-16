"""Codex in a terminal, followed through its rollout and its screen. See docs/harnesses.md."""

import json
import math
import runpy
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

import anyio

import qoqpit.plugin_api as api
from qoqpit.plugin_api import Activity, AgentState, ConversationEvent, Place, Usage, WaitingFor

PROGRAM, ALONE = "codex", "--no-daemon"
ROLLOUTS = "sessions/*/*/*/rollout-*-{id}.jsonl"
CATALOG = runpy.run_path(str(Path(__file__).with_name("catalog.py")))
listed, read_models = CATALOG["listed"], CATALOG["read_models"]
STARTING = runpy.run_path(str(Path(__file__).with_name("start.py")))
START: api.StartChoices = STARTING["START"]
LOGIN = runpy.run_path(str(Path(__file__).with_name("login.py")))["LOGIN"]
ONE_SHOT = runpy.run_path(str(Path(__file__).with_name("one_shot.py")))["one_shot"]
TERMINAL = runpy.run_path(str(Path(__file__).with_name("terminal.py")))
lines_of: Callable[[bytes], list[str]] = TERMINAL["lines_of"]
question_on: Callable[[list[str]], WaitingFor | None] = TERMINAL["question_on"]
SIGNED_OUT: str = TERMINAL["SIGNED_OUT"]
read_composer: Callable[[bytes, bytes], tuple[list[str], bool]] = TERMINAL["read_composer"]
composer_text: Callable[[bytes, list[str], str | None], str | None] = TERMINAL["composer_text"]
matches_wrapped: Callable[[str, str, int], bool] = TERMINAL["matches_wrapped"]
toml_string: Callable[[str], str] = TERMINAL["toml_string"]
QUESTIONS = runpy.run_path(str(Path(__file__).with_name("questions.py")))
question_of: Callable[[bytes, list[ConversationEvent]], api.Found | None] = QUESTIONS["question_of"]
asked_in: Callable[[list[ConversationEvent]], object] = QUESTIONS["asked_in"]
WORKSPACE = runpy.run_path(str(Path(__file__).with_name("workspace_trust.py")))
asked, unanswered, DIALOGS = WORKSPACE["asked"], WORKSPACE["unanswered"], WORKSPACE["DIALOGS"]
PICKER = runpy.run_path(str(Path(__file__).with_name("picker.py")))
ModelChoice, MODEL_COMMAND, PICKER_POLL = PICKER["ModelChoice"], PICKER["COMMAND"], PICKER["POLL"]
ROLLOUT = runpy.run_path(str(Path(__file__).with_name("rollout.py")))
COMMANDS = runpy.run_path(str(Path(__file__).with_name("commands.py")))
SIDE = runpy.run_path(str(Path(__file__).with_name("side_work.py")))
check_followable: Callable[[Place], Awaitable[None]] = ROLLOUT["check_followable"]
Source = Awaitable[tuple[api.FileBoundary, bool, int] | None]
input_source: Callable[[Place, int | None, str | None, float], Source] = ROLLOUT["input_source"]
FIND, TOOLS = ROLLOUT["FIND"], ROLLOUT["TOOLS"]
parse, moment = ROLLOUT["parse"], ROLLOUT["moment"]
words: Callable[[object], str] = ROLLOUT["words"]
tool_call: Callable[[str, str, dict[str, Any], datetime], ConversationEvent] = ROLLOUT["tool_call"]
tool_result = ROLLOUT["tool_result"]
Replies, Sent = ROLLOUT["Replies"], ROLLOUT["Sent"]
State = tuple[Activity, WaitingFor | None]
RESULTS = ("function_call_output", "custom_tool_call_output")
STOP, EXIT = b"\x1b", "/exit"
CAPABILITIES_OF = runpy.run_path(str(Path(__file__).with_name("capabilities.py")))["capabilities"]
CAPABILITIES: api.Capabilities = CAPABILITIES_OF(LOGIN)
UPDATES = runpy.run_path(str(Path(__file__).with_name("update.py")))["Updates"]
Timing = runpy.run_path(str(Path(__file__).with_name("timing.py")))["Timing"]
SERVER = runpy.run_path(str(Path(__file__).with_name("appserver.py")))


@dataclass
class Codex(api.NativeFileHistory):
    native_layout = api.NativeFileLayout("CODEX_HOME", ".codex", ROLLOUTS)
    timing: Timing = field(default_factory=Timing)
    catalog: Sequence[api.Model] = ()
    updates: Any = field(default_factory=UPDATES)
    id: str = "codex"
    name: str = "Codex"
    mark = "mark.svg"
    check_setup = runpy.run_path(str(Path(__file__).with_name("setup_check.py")))["check_setup"]
    copy = runpy.run_path(str(Path(__file__).with_name("conversation_copy.py")))["copy"]

    @property
    def capabilities(self) -> api.Capabilities:
        models, one_shot = tuple(self.catalog), ONE_SHOT(self.catalog)
        return replace(
            CAPABILITIES, models=models, changes=PICKER["CHANGES"], start=START, one_shot=one_shot
        )

    async def launch(self, request: api.LaunchRequest, place: Place) -> api.Launch:
        if request.resume is not None and not request.resume.strip():
            raise ValueError(f"Codex cannot resume {request.resume!r}")
        needs = request.source or api.SourceLaunch()
        command = [PROGRAM, *(("resume",) if request.resume else ()), *needs.options, ALONE]
        command += STARTING["checked"](request, self.catalog)
        await check_followable(place)
        command += await self.updates.prepared(place, request.tell)
        instructions = await STARTING["instructions"](request, place)
        if instructions and request.resume is None:
            command += ["-c", f"developer_instructions={toml_string(instructions)}"]
        command += [request.resume] if request.resume else []
        command = await SERVER["command"](place, request, command[2:], instructions) or command
        environment = {**needs.environment, **needs.secrets}
        return api.Launch(command, request.folder, environment, conversation=request.resume)

    @asynccontextmanager
    async def open(self, running: api.Running, place: Place) -> AsyncIterator["CodexSession"]:
        session = CodexSession(place, running, self.timing)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(session.follow_rollout)
            tasks.start_soon(session.watch_terminal)
            try:
                yield session
            finally:
                tasks.cancel_scope.cancel()


class CodexSession(api.ScreenQuestions):
    def __init__(self, place: Place, running: api.Running, timing: Timing) -> None:
        command = list(running.launch.command)
        folder = SERVER["folder_of"](command)
        alone = command[:1] == [PROGRAM] and ALONE in command
        if running.terminal is None or not (alone or folder):
            raise api.HarnessError("this is not a session the codex plugin launched")
        self.server = None if folder is None else SERVER["Server"](folder)
        self.place, self.terminal, self.timing = place, running.terminal, timing
        self.conversation_id = running.launch.conversation
        self.rollout: str | None = None
        self.rollout_opened, self.old_bytes = False, 0
        self.replies = Replies(command)
        self.pending: list[ConversationEvent] = []
        self.failed: set[object] = set()
        self.sent = Sent()
        self.history = api.HarnessHistory(lambda s: question_of(s, self.history.snapshot()))
        self.reader = api.JsonlReader(place)
        self.base: State = ("idle", None)
        self.screen: WaitingFor | None = None
        self.screen_reason: str | None = None
        self.starting = running.trust_workspace
        self.trust = api.WorkspaceTrust(running, place, *DIALOGS) if self.starting else None
        self.started = self.ended = self.draining = self.drafted = False
        self.heard = self.searched = datetime.min.replace(tzinfo=UTC)
        self.input, self.panels = api.InputConfirmation(), api.CommandPanels("Codex")
        self.model_choice = ModelChoice(place, self.terminal, lines_of, timing.read_timeout)
        self.terminal_typing = api.TerminalTyping(
            place,
            self.terminal,
            self._composer,
            timing.read_timeout,
            running.terminal_input,
            submitted=self.model_choice.submitted,
        )
        self.pid: int | None = None
        self.context = self.replies.context
        self.read_skills, self.commands = COMMANDS["listing"]()
        self.side_take, self.side_look, self.side_work = SIDE["reading"]()
        self.typing = anyio.Lock()
        self.following = anyio.CancelScope()
        self._publish(datetime.now(UTC))

    def _publish(self, at: datetime, state: State | None = None) -> None:
        self.base = state or self.base
        activity, waiting = ("ended", None) if self.ended else self.base
        if self.screen is not None and not self.ended:
            activity, waiting = "waiting", self.screen
        if self.starting and activity == "idle":
            activity = "starting"
        why = SIGNED_OUT.format(place=self.place.name) if waiting == "login" else self.screen_reason
        self.history.publish(activity, at, waiting, reason=why if waiting else None)

    async def watch_terminal(self) -> None:
        while not self.ended:
            with suppress(api.PlaceError, OSError):
                alive = await self._alive()
                await self._find()
                if not alive:
                    await self._end()
                    return
                if self.drafted:
                    await self._submit_draft_later()
                elif self._looking():
                    await self._look()
            await anyio.sleep(
                self.timing.check if self.model_choice.attempt is None else PICKER_POLL
            )

    async def _alive(self) -> bool:
        terminals = await self.place.terminals()
        info = next((info for info in terminals if info.name == self.terminal), None)
        self.pid = None if info is None else info.pid
        return info is not None and info.alive

    async def _find(self, *, now: bool = False) -> None:
        """Find the rollout after the first message and after `/new`."""
        at = datetime.now(UTC)
        recent = at - self.searched < timedelta(seconds=self.timing.find)
        if self.pid is None or (self.rollout is not None and recent and not now):
            return
        self.searched = at
        owner = await self.owner()
        found = await self.place.run(["python3", "-I", "-c", FIND, str(owner)], self.timing.find)
        if found.exit_code != 0 or found.timed_out:
            return
        with suppress(ValueError, TypeError):
            path, earlier = json.loads(found.stdout)
            self._use_rollout(path, earlier)

    def _use_rollout(self, path: str, earlier: int, *, opened: bool = True) -> None:
        self.rollout_opened = opened
        if path != self.rollout:
            self.rollout, self.old_bytes = path, earlier
            self.conversation_id = PurePosixPath(path).stem[-36:]
            self.following.cancel()
            self.history.wake()

    async def owner(self) -> int | None:
        """The process that holds the conversation's files: the server's, else the terminal's."""
        return self.pid if self.server is None else await self.server.owner(self.place, self.pid)

    def _looking(self) -> bool:
        quiet = datetime.now(UTC) - self.heard >= timedelta(seconds=self.timing.quiet)
        return (
            not self.started
            or self.screen is not None
            or self.model_choice.attempt is not None
            or (self.history.asked.shown or asked_in(self.history.snapshot())) is not None
            or (self.base[0] == "working" and quiet)
            or self.panels.watching()
        )

    async def _look(self, keys: bytes = b"") -> bool:
        lines, ready, limit = list[str](), False, self.timing.read_timeout
        with suppress(api.PlaceError), anyio.move_on_after(limit) as scope:
            async with self.place.attach(self.terminal) as attachment:
                screen = await attachment.read()
                lines, has_composer = read_composer(screen, keys)
                if has_composer and keys:
                    scope.deadline, scope.shield = math.inf, True
                    await attachment.send(keys)
                ready = has_composer
                self.history.look(screen)
                if not keys and self.model_choice.attempt is not None:
                    await self.model_choice.observe(
                        screen, composer=composer_text(screen, lines, None) is not None
                    )
        reason = None
        if self.trust is not None and not (keys or ready or self.started) and self.pid is not None:
            reason = await self.trust.look(self.terminal, self.pid, lambda: not self.started)
        self._screen_state(lines, ready=ready, reason=reason)
        return ready

    def _screen_state(self, lines: list[str], *, ready: bool, reason: str | None = None) -> None:
        self.side_look(lines)
        reason = reason or unanswered(lines, self.screen_reason, ready=ready)
        question = "permission" if reason else question_on(lines) if lines else self.screen
        question, taken = self.panels.seen(question, boxed=ready) if lines else (question, None)
        if taken is not None:
            self._add(taken)
        if (question, reason) != (self.screen, self.screen_reason) or (ready and not self.started):
            self.screen, self.screen_reason = question, reason
            self.started = self.started or ready
            self.starting = self.starting and not self.started
            self._publish(datetime.now(UTC))

    async def follow_rollout(self) -> None:
        while not self.draining:
            if (path := self.rollout) is None:
                await self.history.wait()
                continue
            with anyio.CancelScope() as self.following:
                await self.reader.follow(path, self._take)

    def _take(self, path: str, index: int, line: api.FileLine) -> None:
        name = PurePosixPath(path).stem[-36:]
        self.input.read(path, line.data, offset=line.offset)
        activity: Activity = "idle" if self.input.offsets[path] <= self.old_bytes else "working"
        self.read_skills(entry := parse(line.data))
        self.panels.recorded()
        self.sent.see(entry)
        self.side_take(entry)
        self._entry(f"{name}:{index}", entry, activity)
        self.heard = datetime.now(UTC)
        self.history.wake()

    def _entry(self, id: str, entry: dict[str, Any], activity: Activity) -> None:
        payload = entry.get("payload")
        if not isinstance(payload, dict):
            return
        at, kind = moment(entry.get("timestamp")), payload.get("type")
        match entry.get("type"), kind:
            case "event_msg", "thread_settings_applied" if (
                payload.get("thread_id") == self.conversation_id
            ):
                self.model_choice.applied(payload, self.input.record)
            case "event_msg", "task_started":
                self._publish(at, (activity, None))
            case "event_msg", "task_complete":
                self._finish(id, payload, at)
            case "event_msg", "turn_aborted":
                self._flush(None)
                self._publish(at, ("idle", None))
            case "event_msg", "item_completed" if isinstance(payload.get("item"), dict):
                self._item(id, payload["item"], at, activity)
            case "response_item", str() if kind in TOOLS:
                self.pending.append(tool_call(id, kind, payload, at))
            case "response_item", str() if kind in RESULTS:
                self._result(id, payload, at)
            case _ if (reply := self.replies.take(entry["type"], payload, at)) is not None:
                self._flush(reply)

    def _add(self, event: ConversationEvent) -> None:
        if self.history.add(event) and event.kind == "person":
            self.input.observe(event.text)

    def _flush(self, reply: str | None) -> None:
        """Give the agent's events of a reply, once the reply's usage names it."""
        for event in self.pending:
            self._add(replace(event, reply=reply))
        self.pending.clear()

    def _item(self, id: str, item: dict[str, Any], at: datetime, activity: Activity) -> None:
        if item.get("status") == "failed":
            self.failed.add(item.get("id"))
        if item.get("type") == "UserMessage" and words(item.get("content")).strip():
            self._flush(None)
            self._add(self.sent.person(id, item, at, self.input.record))
            self._publish(at, (activity, None))
        elif item.get("type") == "AgentMessage" and (text := words(item.get("content"))):
            self.pending.append(ConversationEvent(id, "assistant", at, text))

    def _result(self, id: str, payload: dict[str, Any], at: datetime) -> None:
        self._flush(None)
        self._add(tool_result(id, payload, at, self.failed))

    def _finish(self, id: str, payload: dict[str, Any], at: datetime) -> None:
        """End the turn, showing any failure as an agent message."""
        self._flush(None)
        error = payload.get("error")
        reason = str(error.get("message") or "").strip() if isinstance(error, dict) else ""
        if reason:
            self._add(ConversationEvent(id, "assistant", at, reason))
        waiting = reason or api.asks(payload.get("last_agent_message"))
        self._publish(at, ("waiting", "question") if waiting else ("idle", None))

    async def _end(self) -> None:
        """Take the rest of the session file, then end the state and the events."""
        self.draining = True
        self.following.cancel()
        await self.input_history()
        self._flush(None)
        self.ended = True
        self._publish(datetime.now(UTC))

    async def input_history(self) -> list[ConversationEvent] | None:
        if self.rollout is None and self.conversation_id is not None:
            find = self.timing.find
            source = await input_source(self.place, await self.owner(), self.conversation_id, find)
            if self.rollout is None and source is not None and (path := source[0].path) is not None:
                self._use_rollout(path, source[2], opened=source[1])
        if (path := self.rollout) is not None and await self.reader.drain(path, self._take):
            return self.history.snapshot()
        return None

    async def _before_paste(self, text: str) -> bool:
        resume = self.conversation_id if not self.rollout_opened else None
        pid = await self.owner()
        if (source := await input_source(self.place, pid, resume, self.timing.find)) is None:
            return False
        boundary, opened, earlier = source
        if boundary.path is None and self.conversation_id is not None:
            return False
        if opened and boundary.path is not None:
            self._use_rollout(boundary.path, earlier)
        return self.input.mark(boundary, api.typed_text(text).strip())

    async def prepare_paste(self, message: api.WaitingInput) -> bool:
        return await self._before_paste(message.text) and await self.input.start_paste(message)

    async def _composer(self, client: api.Attachment, expected: str | None) -> str | None:
        screen = await client.read()
        lines = lines_of(screen)
        draft = composer_text(screen, lines, expected)
        if not (self.trust is not None and self.starting and asked(lines)):
            self._screen_state(lines, ready=draft is not None)
        if expected == MODEL_COMMAND and draft == expected:
            self.model_choice.before_enter(screen)
        if expected is not None and draft and draft != expected and "\n" in draft:
            terminals = await self.place.terminals()
            width = next((info.width for info in terminals if info.name == self.terminal), 0)
            if width and matches_wrapped(draft, expected, width):
                return expected
        return draft

    async def _submit_draft_later(self) -> None:
        async with self.typing:
            if self.drafted:
                try:
                    await self._submit_draft()
                except api.InputUncertainError:
                    self._add(api.uncertain_input_notice())
                    self.history.wake()

    async def _submit_draft(self) -> bool:
        message = self.input.attempt
        if message is None:
            return False
        try:
            text = api.typed_text(message.text)
            if not await self.terminal_typing.submit(message, text, defer=True):
                return False
        except api.InputUncertainError:
            self.drafted = False
            raise
        self.drafted = False
        self.input.finish()
        return True

    async def state(self) -> AgentState:
        return self.history.state

    def states(self) -> AsyncIterator[AgentState]:
        return self.history.states(lambda: self.ended)

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        return self.history.events(after, lambda: self.ended)

    async def usage(self) -> list[Usage]:
        return list(self.replies.usage.values())

    async def conversation(self) -> str | None:
        if self.rollout is None and not self.ended:
            with suppress(api.PlaceError):
                if await self._alive():
                    await self._find(now=True)
        return self.conversation_id

    def _begun(self) -> bool:
        return self.started or self.screen is not None or self.ended

    async def send(self, text: str) -> api.Delivery:
        return await self.try_input(api.WaitingInput(text)) or "queued"

    async def try_input(self, message: api.WaitingInput) -> api.Delivery | None:
        if message.changed is None:
            await self.history.until(self._begun, self.timing.start)
        async with self.typing:
            if self.ended:
                raise api.SessionEndedError("Codex has ended")
            if self.drafted or not await self.input.confirmed(self.place, self.timing.read_timeout):
                return None
            working = self.history.state.activity == "working"
            if self.model_choice.attempt is not None or (working and message.text == MODEL_COMMAND):
                return None
            if message.from_agent and not working and await SERVER["deliver"](self, message):
                return "delivered"
            typing = api.TypingText(api.typed_text(message.text), self.timing.paste)
            sent = await self.terminal_typing.type(message, typing, self.prepare_paste, defer=True)
            self.panels.typed(message.text if sent else "", self.input.boundary)
            if sent is not False:
                self.input.finish()
            if sent is None:
                return None
            self.drafted = not sent
            return "delivered" if sent and not working else "queued"

    async def change(self, change: api.Change) -> api.ChangeOutcome:
        async with self.typing:
            typed: api.ChangeOutcome = await self.model_choice.change(self, change)
        outcome: api.ChangeOutcome = await self.replies.finished(change, typed, lambda: self.ended)
        return outcome

    async def stop(self) -> None:
        if self.history.state.activity == "working":
            async with self.typing:
                await self._look(STOP)

    async def end(self) -> None:
        await self.history.until(self._begun, self.timing.start)
        if self.ended:
            return
        await self.stop()
        async with self.typing:
            if not self.drafted and not await self.input.confirmed(
                self.place, self.timing.read_timeout
            ):
                raise api.HarnessError("Confirm the pending input in the Codex terminal.")
            sent = False
            if not self.drafted and await self._look(api.paste_keys(EXIT)):
                await anyio.sleep(self.timing.paste)
                sent = await self._look(b"\r")
            if not sent and not self.ended:
                raise api.HarnessError("Codex shows no message box for /exit; end its terminal")
        await self.history.until(lambda: self.ended, self.timing.end)
        if not self.ended:
            raise api.HarnessError(f"Codex did not end within {self.timing.end} seconds")


def setup(plugin: api.Plugin) -> None:
    codex = Codex()

    async def read_catalog() -> None:
        codex.catalog = await read_models()

    plugin.run(read_catalog)
    plugin.contribute(api.HARNESSES, codex)

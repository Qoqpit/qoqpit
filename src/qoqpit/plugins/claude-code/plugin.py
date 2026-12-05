"""Claude Code, as a harness: `claude` in a terminal of the place, with hooks for that
launch only (`hook.py`), which write each event's state into the launch's `state.jsonl`
and name the transcript, the source of the conversation and usage. A message is typed
into the terminal. A question Claude Code asks there is reported as waiting and never
answered by the plugin. docs/harnesses.md tells what each part relies on."""

import json
import runpy
from collections.abc import AsyncIterator, Awaitable, Callable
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
HOOK, SETTINGS, STATE = FILES["HOOK"], FILES["SETTINGS"], FILES["STATE"]
HOOK_SOURCE: bytes = FILES["HOOK_SOURCE"]
settings: Callable[[str, str | None], bytes] = FILES["settings"]
read: Callable[[Place, str], Awaitable[bytes]] = FILES["read"]
State = tuple[Activity, WaitingFor | None]
KNOWN = (("idle", None), ("working", None), ("waiting", "question"), ("waiting", "permission"))
TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
"""A reply's usage, as `Usage` counts it: fresh input, cache writes, cache reads, output."""
INTERRUPTED = "[Request interrupted by user"
COMMANDS = ("<command-", "<local-command-", "<bash-")
"""How the transcript records a command typed in the terminal, and its output."""
SYNTHETIC = "<synthetic>"
"""The model of the replies Claude Code writes itself, with no tokens used."""
STOP, EXIT = b"\x1b", "/exit"
LOGIN = runpy.run_path(str(Path(__file__).with_name("login.py")))["LOGIN"]
TEXT = runpy.run_path(str(Path(__file__).with_name("text.py")))
person_text: Callable[[str], str] = TEXT["person_text"]
question_on: Callable[[bytes], WaitingFor | None] = TEXT["question_on"]
message_keys: Callable[[str], tuple[str, bytes]] = TEXT["message_keys"]
MOVES: tuple[str, ...] = TEXT["MOVES"]
followed: Callable[[bytes], bytes] = TEXT["followed"]
parse: Callable[[bytes], dict[str, Any]] = TEXT["parse"]
moment: Callable[[object], datetime] = TEXT["moment"]
blocks: Callable[[object], list[dict[str, Any]]] = TEXT["blocks"]
texts: Callable[[object], list[str]] = TEXT["texts"]
CAPABILITIES = api.Capabilities(terminal=True, resume=True, reports_state=True, login=LOGIN)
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
class ClaudeCode:
    timing: Timing = field(default_factory=Timing)
    id: str = "claude-code"
    name: str = "Claude Code"
    capabilities: api.Capabilities = CAPABILITIES
    folders: dict[tuple[str, str], str] = field(default_factory=dict)

    async def launch(self, request: api.LaunchRequest, place: Place) -> api.Launch:
        if request.model is not None and request.source is None:
            raise ValueError(f"Claude Code starts with its own model here, not {request.model}")
        try:
            conversation = str(UUID(request.resume or str(uuid5(NAMESPACE, request.session))))
        except ValueError:
            raise ValueError(f"Claude Code cannot resume {request.resume!r}") from None
        reference = None if request.kind_folder is None else f"{request.kind_folder}/reference"
        if reference is not None and (await place.run(["test", "-d", reference], 10)).exit_code:
            reference = None
        earlier = self.folders.get((place.id, request.session))
        kept = b"" if earlier is None else followed(await read(place, f"{earlier}/{STATE}"))
        folder = await place.prepare(request.session, {STATE: kept})
        files = {HOOK: HOOK_SOURCE, SETTINGS: settings(folder, reference), STATE: kept}
        folder = await place.prepare(request.session, files)
        self.folders[place.id, request.session] = folder
        start = "--session-id" if request.resume is None else "--resume"
        command = ["claude", start, conversation, "--settings", f"{folder}/{SETTINGS}"]
        needs = request.source or api.SourceLaunch()
        command[1:1] = needs.options
        command += ["--model", request.model] if request.model is not None else []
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


class ClaudeSession:
    def __init__(self, place: Place, running: api.Running, timing: Timing) -> None:
        command = list(running.launch.command)
        if running.terminal is None or "--settings" not in command:
            raise api.HarnessError("this is not a session the claude-code plugin launched")
        self.place, self.terminal, self.timing = place, running.terminal, timing
        launched = PurePosixPath(command[command.index("--settings") + 1]).parent
        self.state_file = f"{launched}/{STATE}"
        self.conversation_id = running.launch.conversation
        self.transcript: str | None = None
        self.taken, self.ids, self.replies = dict[str, int](), dict[str, int](), dict[str, Usage]()
        self.events_, self.history = list[ConversationEvent](), list[AgentState]()
        self.base: State = ("idle", None)
        self.screen: WaitingFor | None = None
        self.started: datetime | None = None
        self.asking = self.prompted = self.ended = self.finished = False
        self.reported = datetime.min.replace(tzinfo=UTC)
        """When the hooks last reported a state."""
        self.held, self.queue = list[api.WaitingInput](), list[tuple[str, datetime]]()
        self.input = api.InputConfirmation()
        self.sending = anyio.Lock()
        self.typing, self.changed = anyio.Lock(), anyio.Event()
        self.following = anyio.CancelScope()

    async def begin(self, tasks: TaskGroup) -> None:
        self.tasks = tasks
        for line in (lines := (await read(self.place, self.state_file)).split(b"\n")[:-1]):
            self._hook(line)
        if self.transcript is not None:
            self._take(self.transcript, (await read(self.place, self.transcript)).split(b"\n")[:-1])
        self.history = self.history or [AgentState("idle", datetime.now(UTC))]
        tasks.start_soon(self._follow_hooks, len(lines))
        tasks.start_soon(self._follow_transcripts)
        tasks.start_soon(self._check)

    def _wake(self) -> None:
        self.changed.set()
        self.changed = anyio.Event()

    async def _until(self, done: Callable[[], bool], seconds: float) -> None:
        with anyio.move_on_after(seconds):
            while not done():
                await self.changed.wait()

    def _publish(self, at: datetime) -> None:
        activity, waiting = ("ended", None) if self.ended else self.base
        if self.screen is not None and not self.ended:
            activity, waiting = "waiting", self.screen
        last = self.history[-1] if self.history else None
        if last is None or (last.activity, last.waiting_for) != (activity, waiting):
            since = at if last is None else max(at, last.since)
            self.history.append(AgentState(activity, since, waiting))
        if self.held:
            self.tasks.start_soon(self._type_held)
        self._wake()

    def _set(self, state: State, at: datetime, *, asking: bool) -> None:
        self.base, self.asking = state, asking
        self._publish(at)

    def _later(self, activity: Activity, at: datetime) -> None:
        """A state the transcript shows, unless the hooks reported one since."""
        if at > self.reported and not self.ended:
            self._set((activity, None), at, asking=False)

    async def _follow_hooks(self, skip: int) -> None:
        index = 0
        async for line in self.place.follow(self.state_file, from_start=True):
            if (index := index + 1) > skip:
                self._hook(line)

    def _hook(self, raw: bytes) -> None:
        line = parse(raw)
        at, event, path = moment(line.get("at")), line.get("event"), line.get("transcript")
        if isinstance(path, str) and (event in MOVES or self.transcript is None):
            self._move(path, line.get("conversation"))
        self.reported = max(self.reported, at) if event in MOVES else self.reported
        self.started = at if event == "SessionStart" else self.started
        self.prompted = self.prompted or event == "UserPromptSubmit"
        state = tuple(line.get("state") or ())
        if state == ("ended", None):
            self._end(at)
        elif state in KNOWN and not self.ended:
            self.reported = max(self.reported, at)
            self._set(cast("State", state), at, asking=state[0] == "waiting" and event != "Stop")

    def _move(self, path: str, conversation: object) -> None:
        """Follow the transcript the hooks name, as Claude Code begins another on `/clear`."""
        if path != self.transcript:
            self.transcript = path
            if isinstance(conversation, str):
                self.conversation_id = conversation
            self.following.cancel()
            self._wake()

    async def _follow_transcripts(self) -> None:
        while not self.finished:
            if (path := self.transcript) is None:
                await self.changed.wait()
                continue
            with anyio.CancelScope() as self.following:
                index = 0
                async for line in self.place.follow(path, from_start=True):
                    if (index := index + 1) > self.taken.get(path, 0):
                        self._take(path, [line])

    def _take(self, path: str, lines: list[bytes]) -> None:
        for line in lines:
            self.taken[path] = self.taken.get(path, 0) + 1
            self.input.read(path, line)
            self._entry(parse(line))
        self._wake()

    def _entry(self, entry: dict[str, Any]) -> None:
        message, uuid = entry.get("message"), entry.get("uuid")
        if entry.get("type") == "queue-operation":
            text = person_text(str(entry.get("content")))
            self._queued(entry.get("operation"), text, moment(entry.get("timestamp")))
        if entry.get("isSidechain") or not isinstance(uuid, str):
            return
        at, attachment = moment(entry.get("timestamp")), entry.get("attachment")
        match entry.get("type"):
            case "assistant" if isinstance(message, dict):
                self._reply(uuid, message, at)
            case "user" if isinstance(message, dict) and not entry.get("isMeta"):
                self._user(uuid, message.get("content"), at)
            case "attachment" if (
                isinstance(attachment, dict) and attachment.get("type") == "queued_command"
            ):
                if attachment.get("commandMode", "prompt") == "prompt":
                    self._person(uuid, texts([{"text": attachment.get("prompt")}]), at)

    def _queued(self, operation: object, text: str, at: datetime) -> None:
        """Note an operation on Claude Code's queue; an unknown one leaves nothing known."""
        kept = [(queued, when) for queued, when in self.queue if queued != text]
        changed = {"enqueue": [*self.queue, (text, at)], "dequeue": self.queue[1:], "remove": kept}
        self.queue = changed.get(str(operation), [])

    def _add(self, event: ConversationEvent) -> None:
        if event.id not in self.ids:
            self.ids[event.id] = len(self.events_)
            self.events_.append(event)
            if event.kind == "person":
                self.input.observe(event.text)

    def _reply(self, uuid: str, message: dict[str, Any], at: datetime) -> None:
        reply, model, usage = message.get("id"), message.get("model"), message.get("usage")
        if not isinstance(reply, str):
            return
        if isinstance(model, str) and model != SYNTHETIC and isinstance(usage, dict):
            counts = [value if isinstance(value := usage.get(name), int) else 0 for name in TOKENS]
            fresh, written, cached, output = counts
            self.replies[reply] = Usage(reply, model, fresh, written, cached, output, at)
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
        if isinstance(content, str):
            if not content.startswith(COMMANDS):
                self._person(uuid, [content], at)
            return
        parts = blocks(content)
        words = texts([part for part in parts if part.get("type") == "text"])
        if len(parts) == len(words) == 1 and words[0].startswith(INTERRUPTED):
            self._later("idle", at)
            return
        for index, part in enumerate(parts):
            if part.get("type") == "tool_result":
                result = part.get("content")
                text = result if isinstance(result, str) else "\n".join(texts(result))
                call, error = part.get("tool_use_id"), part.get("is_error") is True
                id = f"{uuid}:{index}"
                self._add(ConversationEvent(id, "tool-result", at, text, None, None, call, error))
                self._later("working", at)
        self._person(uuid, words, at)

    def _person(self, uuid: str, words: list[str], at: datetime) -> None:
        if words:
            text = person_text("\n".join(words))
            self._add(ConversationEvent(uuid, "person", at, text, position=self.input.record))
            self._queued("remove", text, at)
            if self.held and self.input.witness is not None:
                self.tasks.start_soon(self._type_held)
            self._later("working", at)

    def _end(self, at: datetime) -> None:
        if not self.ended:
            self.ended = True
            self._publish(at)
            self.tasks.start_soon(self._drain)

    async def _drain(self) -> None:
        """Take the rest of the transcript, then end the events."""
        self.following.cancel()
        if self.transcript is not None:
            lines = (await read(self.place, self.transcript)).split(b"\n")[:-1]
            self._take(self.transcript, lines[self.taken.get(self.transcript, 0) :])
        self.finished = True
        self._wake()

    async def _check(self) -> None:
        while not self.ended:
            with suppress(api.PlaceError):
                terminals = await self.place.terminals()
                info = next((info for info in terminals if info.name == self.terminal), None)
                if info is None or not info.alive:
                    self._end(datetime.now(UTC))
                    return
                if not self.prompted:
                    await self._look()
                await self._quiet(info.pid)
                if self.held:
                    await self._type_held()
            await anyio.sleep(self.timing.check)

    async def _look(self) -> None:
        screen = b""
        with anyio.move_on_after(self.timing.read_timeout):
            async with self.place.attach(self.terminal) as attachment:
                screen = await attachment.read()
        if (question := question_on(screen)) != self.screen:
            self.screen = question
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
        question: Claude Code has started and asks nothing."""
        if self.ended or self.started is None or self.asking:
            return False
        if not self.prompted:
            settled = self.started + timedelta(seconds=self.timing.settle)
            await anyio.sleep(max(0, (settled - datetime.now(UTC)).total_seconds()))
            await self._look()
        return self.screen is None

    async def _type(self, *keys: bytes, message: api.WaitingInput | None = None) -> bool:
        async with self.typing, self.place.attach(self.terminal) as attachment:
            for index, key in enumerate(keys):
                await anyio.sleep(self.timing.paste if index else 0)
                if index == 0 and message is not None and not await self.input.start_paste(message):
                    return False
                try:
                    await attachment.send(key)
                except api.PlaceError as failure:
                    if index:
                        raise api.InputUncertainError("tmux did not confirm the Enter") from failure
                    raise
            if message is not None:
                message.state = "accepted"
        return True

    async def _type_message(self, message: api.WaitingInput) -> bool:
        written, keys = message_keys(message.text)
        if self.transcript is None or not await self.input.begin(
            self.place, self.transcript, person_text(written), self.timing.read_timeout
        ):
            return False
        try:
            with anyio.CancelScope(shield=True):
                typed = await self._type(keys, b"\r", message=message)
        except api.InputUncertainError:
            await message.unconfirmed()
            raise
        except api.PlaceError:
            self.input.finish()
            return False
        self.input.finish()
        return typed

    async def _type_held(self) -> None:
        async with self.sending:
            if not await self.input.confirmed(self.place, self.timing.read_timeout):
                return
            while self.held and await self._typable():
                if self.held[0].state == "removed":
                    self.held.pop(0)
                    continue
                try:
                    if not await self._type_message(self.held[0]):
                        return
                except api.InputUncertainError:
                    self.held.pop(0)
                    self._add(api.uncertain_input_notice())
                    self._wake()
                    return
                self.held.pop(0)

    async def _items[T](
        self, items: list[T], at: int, done: Callable[[], bool]
    ) -> AsyncIterator[T]:
        """Items from `at` on, as they come, until `done` once all were given."""
        while True:
            while at < len(items):
                yield items[at]
                at += 1
            if done():
                return
            await self.changed.wait()

    async def state(self) -> AgentState:
        return self.history[-1]

    def states(self) -> AsyncIterator[AgentState]:
        return self._items(self.history, len(self.history) - 1, lambda: self.ended)

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        if after is not None and after not in self.ids:
            raise ValueError(f"there is no event {after} in this conversation")
        index = 0 if after is None else self.ids[after] + 1
        return self._items(self.events_, index, lambda: self.finished)

    async def usage(self) -> list[Usage]:
        return list(self.replies.values())

    async def conversation(self) -> str | None:
        return self.conversation_id

    async def send(self, text: str) -> api.Delivery:
        return await self.send_waiting(api.WaitingInput(text))

    async def send_waiting(self, message: api.WaitingInput) -> api.Delivery:
        await self._until(lambda: self.started is not None or self.ended, self.timing.start)
        async with self.sending:
            if self.ended:
                raise api.SessionEndedError("Claude Code has ended")
            if (
                self.held
                or not await self.input.confirmed(self.place, self.timing.read_timeout)
                or not await self._typable()
            ):
                self.held.append(message)
                return "queued"
            working = self.history[-1].activity == "working"
            if await self._type_message(message):
                return "queued" if working else "delivered"
            self.held.append(message)
            return "queued"

    async def holds(self, text: str) -> bool | None:
        now = [queued for queued, at in self.queue if self.started and at >= self.started]
        held = [person_text(message.text) for message in self.held if message.state != "removed"]
        return True if person_text(text) in [*now, *held] else None

    async def stop(self) -> None:
        if self.history[-1].activity == "working":
            await self._type(STOP)

    async def end(self) -> None:
        if self.ended:
            return
        await self.stop()
        async with self.sending:
            if not await self.input.confirmed(self.place, self.timing.read_timeout):
                raise api.HarnessError("Confirm the pending input in the Claude Code terminal.")
            if not await self._typable():
                raise api.HarnessError(
                    "Claude Code asks a question in its terminal; end the terminal"
                )
            if not await self._type_message(api.WaitingInput(EXIT)):
                raise api.HarnessError("Claude Code's terminal input could not be prepared.")
        await self._until(lambda: self.ended, self.timing.end)
        if not self.ended:
            raise api.HarnessError(f"Claude Code did not end within {self.timing.end} seconds")


def setup(plugin: api.Plugin) -> None:
    plugin.contribute(api.HARNESSES, ClaudeCode())

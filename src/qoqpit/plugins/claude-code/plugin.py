"""Claude Code, as a harness: `claude` in a terminal of the place, with hooks for that
launch only (`hook.py`), which write each event's state into the launch's `state.jsonl`
and name the transcript, the source of the conversation and usage. A message is typed
into the terminal. A question Claude Code asks there is reported as waiting and never
answered by the plugin. docs/harnesses.md tells what each part relies on."""

import json
import re
import shlex
from collections.abc import AsyncIterator, Callable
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
"""A new session's conversation is the UUID of the session's id in this namespace, so a
launch made again for the session names the same conversation."""
MOVES = ("SessionStart", "Kept")
HOOK, SETTINGS, STATE = "hook.py", "settings.json", "state.jsonl"
HOOK_SOURCE = (Path(__file__).parent / HOOK).read_bytes()
HOOKED = "SessionStart UserPromptSubmit PreToolUse PermissionRequest Stop StopFailure SessionEnd"
State = tuple[Activity, WaitingFor | None]
KNOWN = (("idle", None), ("working", None), ("waiting", "question"), ("waiting", "permission"))
TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
"""A reply's usage, as `Usage` counts it: fresh input, cache writes, cache reads, output."""
INTERRUPTED = "[Request interrupted by user"
COMMANDS = ("<command-", "<local-command-", "<bash-")
"""How the transcript records a command typed in the terminal, and its output."""
SYNTHETIC = "<synthetic>"
"""The model of the replies Claude Code writes itself, with no tokens used."""
PASTED = re.compile(
    r'\n*<pasted_content id="([^"]*)">\n(.*?)\n</pasted_content id="\1">\n?', re.DOTALL
)
ESCAPED = re.compile(r"<\\(/?)pasted_content(?![\w-])")
FOOTERS = ("Enter to confirm", "Esc to cancel", "Esc to exit", "Esc to close")
"""What the last lines of the screen show while Claude Code asks a question."""
CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
PASTE, STOP, EXIT = (b"\x1b[200~", b"\x1b[201~"), b"\x1b", "/exit"
CAPABILITIES = api.Capabilities(terminal=True, resume=True, reports_state=True)
REFERENCE = "Your reference material is in {}; read files there when you need them."


@dataclass(frozen=True)
class Timing:
    """Seconds it waits: between looks; in a quiet working state before reading the status;
    for the start; before reading the screen; between a paste and its Enter; for the end."""

    check: float = 1.0
    quiet: float = 5.0
    start: float = 5.0
    settle: float = 1.0
    paste: float = 0.3
    end: float = 10.0


def settings(folder: str, reference: str | None) -> bytes:
    command = f"python3 -I {shlex.quote(f'{folder}/{HOOK}')}"
    hook = [{"hooks": [{"type": "command", "command": command}]}]
    written: dict[str, Any] = {"hooks": dict.fromkeys(HOOKED.split(), hook)}
    if reference is not None:
        written["permissions"] = {"allow": [f"Read(/{reference}/**)"]}
    return json.dumps(written, indent=2).encode()


def followed(record: bytes) -> bytes:
    """What a launch made again keeps of the earlier launch's record: the transcript it
    followed and when it last heard, and none of the state of a program that has ended."""
    kept: dict[str, Any] = {}
    for line in map(parse, record.split(b"\n")[:-1]):
        if isinstance(line.get("transcript"), str) and (line.get("event") in MOVES or not kept):
            kept = {key: line.get(key) for key in ("transcript", "conversation")}
        kept = kept and kept | {"event": "Kept", "at": line.get("at")}
    return json.dumps(kept).encode() + b"\n" if kept else b""


def parse(line: bytes) -> dict[str, Any]:
    with suppress(ValueError):
        return value if isinstance(value := json.loads(line), dict) else {}
    return {}


async def read(place: Place, path: str) -> bytes:
    with suppress(FileNotFoundError):
        return await place.read_file(path)
    return b""


def moment(value: object) -> datetime:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, UTC)
    with suppress(ValueError, TypeError):
        return datetime.fromisoformat(str(value))
    return datetime.now(UTC)


def person_text(text: str) -> str:
    """What the person wrote, from the transcript, which wraps a long paste in tags and
    escapes the person's own text that looks like them."""
    text = PASTED.sub(lambda match: match[2], text)
    return ESCAPED.sub(r"<\1pasted_content", text).strip()


def blocks(content: object) -> list[dict[str, Any]]:
    return [item for item in content if isinstance(item, dict)] if isinstance(content, list) else []


def texts(content: object) -> list[str]:
    return [item["text"] for item in blocks(content) if isinstance(item.get("text"), str)]


def question_on(screen: bytes) -> WaitingFor | None:
    """What a question Claude Code shows on the screen waits for, if it shows one."""
    raw = screen.replace(b"\r", b"").split(b"\n")
    lines = [" ".join(CODES.sub(b" ", line).decode(errors="replace").split()) for line in raw]
    lines = [line for line in lines if line]
    if not any(footer in line for line in lines[-3:] for footer in FOOTERS):
        return None
    return "permission" if any("trust" in line.lower() for line in lines[-15:]) else "question"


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
        self.held, self.queue = list[str](), list[tuple[str, datetime]]()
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
            self._add(ConversationEvent(uuid, "person", at, text := person_text("\n".join(words))))
            self._queued("remove", text, at)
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
            await anyio.sleep(self.timing.check)

    async def _look(self) -> None:
        screen = b""
        with anyio.move_on_after(self.timing.check):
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

    async def _type(self, *keys: bytes) -> None:
        async with self.typing, self.place.attach(self.terminal) as attachment:
            for index, key in enumerate(keys):
                await anyio.sleep(self.timing.paste if index else 0)
                await attachment.send(key)

    async def _type_message(self, text: str) -> None:
        text = CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
        pasted = "\n" in text or "\t" in text
        await self._type(PASTE[0] + text.encode() + PASTE[1] if pasted else text.encode(), b"\r")

    async def _type_held(self) -> None:
        while await self._typable() and self.held:
            await self._type_message(self.held.pop(0))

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
        await self._until(lambda: self.started is not None or self.ended, self.timing.start)
        if self.ended:
            raise api.SessionEndedError("Claude Code has ended")
        if self.held or not await self._typable():
            self.held.append(text)
            return "queued"
        working = self.history[-1].activity == "working"
        await self._type_message(text)
        return "queued" if working else "delivered"

    async def holds(self, text: str) -> bool | None:
        """True while it holds it, or Claude Code has queued it since it started; never False."""
        now = [queued for queued, at in self.queue if self.started and at >= self.started]
        return True if person_text(text) in [*now, *map(person_text, self.held)] else None

    async def stop(self) -> None:
        if self.history[-1].activity == "working":
            await self._type(STOP)

    async def end(self) -> None:
        if self.ended:
            return
        await self.stop()
        if not await self._typable():
            raise api.HarnessError("Claude Code asks a question in its terminal; end the terminal")
        await self._type_message(EXIT)
        await self._until(lambda: self.ended, self.timing.end)
        if not self.ended:
            raise api.HarnessError(f"Claude Code did not end within {self.timing.end} seconds")


def setup(plugin: api.Plugin) -> None:
    plugin.contribute(api.HARNESSES, ClaudeCode())

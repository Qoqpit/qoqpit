"""Codex in a terminal, followed through its rollout and its screen. See docs/harnesses.md."""

import json
import re
import subprocess
import threading
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

import anyio

import qoqpit.plugin_api as api
from qoqpit.plugin_api import Activity, AgentState, ConversationEvent, Place, Usage, WaitingFor

PROGRAM, ALONE = "codex", "--no-daemon"
"""`--no-daemon` keeps the agent in the terminal's own process rather than in a server that
sessions share, so the agent ends with its terminal and holds its own session file."""
FIND = (Path(__file__).parent / "find.py").read_text()
State = tuple[Activity, WaitingFor | None]
TOOLS = {"function_call": "arguments", "custom_tool_call": "input", "local_shell_call": "action"}
"""The model's tool calls in a session file, and the field that holds each one's input."""
RESULTS = ("function_call_output", "custom_tool_call_output")
ASKING = re.compile(r"\benter\b\W{0,3}(?:to )?(?:confirm|continue)\b", re.IGNORECASE)
"""The footer of a question on Codex's screen: `Press enter to confirm or esc to cancel`,
`enter confirm · esc skip`, `enter continue · esc back`, `Press enter to continue`."""
PERMISSION = re.compile(r"\btrust|\bapprov|\ballow\b|would you like to run", re.IGNORECASE)
BOX, RULE, FOOTER = "\u203a", "\u2500", 3
CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
PASTE, STOP, EXIT = (b"\x1b[200~", b"\x1b[201~"), b"\x1b", "/exit"
REFERENCE = "Your reference material is in {}; read files there when you need them."


@dataclass(frozen=True)
class Timing:
    """Seconds it waits: between looks; quiet while working before it reads the screen; between
    searches for the session file; for the start; between a paste and its Enter; for the end."""

    check: float = 1.0
    quiet: float = 2.0
    find: float = 10.0
    start: float = 10.0
    paste: float = 0.3
    end: float = 10.0


def listed(catalog: bytes) -> tuple[api.Model, ...]:
    """The models of `codex debug models` that Codex lists for people, once each."""
    models: dict[str, api.Model] = {}
    with suppress(ValueError, TypeError, AttributeError, KeyError):
        for model in json.loads(catalog)["models"]:
            slug, name = model["slug"], " ".join(str(model.get("display_name") or "").split())
            if model.get("visibility") == "list" and isinstance(slug, str) and slug.strip():
                models.setdefault(slug, api.Model(slug, name or slug))
    return tuple(models.values())


def read_models(program: str = PROGRAM) -> tuple[api.Model, ...]:
    try:
        done = subprocess.run(  # noqa: S603 - the program and its arguments, no shell
            [program, "debug", "models"], capture_output=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return ()
    return listed(done.stdout) if done.returncode == 0 else ()


def toml_string(text: str) -> str:
    """`text` as a TOML string, which `-c key=value` takes as it is."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def parse(line: bytes) -> dict[str, Any]:
    with suppress(ValueError):
        return value if isinstance(value := json.loads(line), dict) else {}
    return {}


def moment(value: object) -> datetime:
    with suppress(ValueError, TypeError):
        return datetime.fromisoformat(str(value))
    return datetime.now(UTC)


def words(content: object) -> str:
    parts = content if isinstance(content, list) else []
    texts = [p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)]
    return "\n".join(texts)


def asks(last: object) -> bool:
    """Whether the agent's last words are a question to the person."""
    return isinstance(last, str) and last.rstrip().rstrip("*_`)\"'»").endswith("?")


def lines_of(screen: bytes) -> list[str]:
    raw = screen.replace(b"\r", b"").split(b"\n")
    lines = [" ".join(CODES.sub(b" ", line).decode(errors="replace").split()) for line in raw]
    return [line for line in lines if line]


def question_on(lines: list[str]) -> WaitingFor | None:
    """What a question Codex shows on the screen waits for, if it shows one."""
    if not any(ASKING.search(line) for line in lines[-2:]):
        return None
    return "permission" if any(PERMISSION.search(line) for line in lines[-20:]) else "question"


def box_on(lines: list[str]) -> bool:
    """Recognize the framed composer near the foot of the current screen."""
    match [index for index, line in enumerate(lines) if set(line) == {RULE}][-2:]:
        case [above, below] if below >= len(lines) - FOOTER - 1 and question_on(lines) is None:
            return below > above + 1 and lines[above + 1].startswith(BOX + " ")
    return False


def pasted(text: str) -> bytes:
    text = CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    return PASTE[0] + text.encode() + PASTE[1]


def tool_input(kind: str, payload: dict[str, Any]) -> str:
    value = payload.get(TOOLS[kind])
    if isinstance(value, str):
        with suppress(ValueError):
            json.loads(value)
            return value
        return json.dumps({"input": value}, ensure_ascii=False)
    return json.dumps(value if isinstance(value, dict) else {}, ensure_ascii=False)


def output_of(output: object) -> str:
    output = output.get("content") if isinstance(output, dict) else output
    return output if isinstance(output, str) else words(output)


@dataclass
class Codex:
    timing: Timing = field(default_factory=Timing)
    catalog: Sequence[api.Model] = ()
    """The models Codex lists (`read_models`)."""
    id: str = "codex"
    name: str = "Codex"

    @property
    def capabilities(self) -> api.Capabilities:
        return api.Capabilities(
            terminal=True, resume=True, reports_state=False, models=tuple(self.catalog)
        )

    async def launch(self, request: api.LaunchRequest, place: Place) -> api.Launch:
        offered = {model.id for model in self.catalog}
        if request.source is None and request.model not in {None, *offered}:
            raise ValueError(f"Codex offers no model {request.model!r}")
        if request.resume is not None and not request.resume.strip():
            raise ValueError(f"Codex cannot resume {request.resume!r}")
        needs = request.source or api.SourceLaunch()
        command = [PROGRAM, *(("resume",) if request.resume else ()), *needs.options, ALONE]
        command += ["--model", request.model] if request.model is not None else []
        supported = False
        with suppress(FileNotFoundError):
            probe = await place.run(["python3", "-I", "-c", FIND], 10)
            supported = probe.exit_code == 0 and not probe.timed_out
        if not supported:
            raise api.HarnessError(
                f"Codex cannot be followed in {place.name}: "
                "its transcript needs Python 3 on Linux with readable /proc file descriptors"
            )
        instructions = request.instructions or ""
        reference = f"{request.kind_folder}/reference"
        if request.kind_folder and not (await place.run(["test", "-d", reference], 10)).exit_code:
            instructions += "\n\n" + REFERENCE.format(reference)
        if instructions.strip() and request.resume is None:
            command += ["-c", f"developer_instructions={toml_string(instructions.strip())}"]
        command += [request.resume] if request.resume else []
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


class CodexSession:
    def __init__(self, place: Place, running: api.Running, timing: Timing) -> None:
        command = list(running.launch.command)
        if running.terminal is None or command[:1] != [PROGRAM] or ALONE not in command:
            raise api.HarnessError("this is not a session the codex plugin launched")
        self.place, self.terminal, self.timing = place, running.terminal, timing
        self.conversation_id = running.launch.conversation
        self.rollout: str | None = None
        self.taken, self.ids, self.replies = dict[str, int](), dict[str, int](), dict[str, Usage]()
        self.events_, self.pending = list[ConversationEvent](), list[ConversationEvent]()
        self.history, self.failed = [AgentState("idle", datetime.now(UTC))], set[object]()
        self.base: State = ("idle", None)
        self.screen: WaitingFor | None = None
        self.started = self.ended = self.finished = False
        self.heard = self.searched = datetime.min.replace(tzinfo=UTC)
        self.held: list[str] = []
        """Messages to type, the first of them pasted already when `drafted`."""
        self.drafted, self.given, self.typed = False, 0, 0
        self.pid: int | None = None
        self.typing, self.changed = anyio.Lock(), anyio.Event()
        self.following = anyio.CancelScope()

    def _wake(self) -> None:
        self.changed.set()
        self.changed = anyio.Event()

    async def _until(self, done: Callable[[], bool], seconds: float) -> None:
        with anyio.move_on_after(seconds):
            while not done():
                await self.changed.wait()

    def _publish(self, at: datetime, state: State | None = None) -> None:
        self.base = state or self.base
        activity, waiting = ("ended", None) if self.ended else self.base
        if self.screen is not None and not self.ended:
            activity, waiting = "waiting", self.screen
        last = self.history[-1]
        if (last.activity, last.waiting_for) != (activity, waiting):
            self.history.append(AgentState(activity, max(at, last.since), waiting))
        self._wake()

    async def watch_terminal(self) -> None:
        while not self.ended:
            with suppress(api.PlaceError):
                alive = await self._alive()
                await self._find()
                if not alive:
                    await self._end()
                    return
                if self.held:
                    await self._type_held()
                elif self._looking():
                    await self._look()
            await anyio.sleep(self.timing.check)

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
        found = await self.place.run(["python3", "-I", "-c", FIND, str(self.pid)], self.timing.find)
        if found.exit_code != 0 or found.timed_out:
            return
        paths = found.stdout.decode(errors="replace").splitlines()
        if len(paths) == 1 and paths[0] != self.rollout:
            self.rollout = path = paths[0]
            self.conversation_id = PurePosixPath(path).stem[-36:]
            self.following.cancel()
            self._wake()

    def _looking(self) -> bool:
        quiet = datetime.now(UTC) - self.heard >= timedelta(seconds=self.timing.quiet)
        return not self.started or self.screen is not None or (self.base[0] == "working" and quiet)

    async def _look(self, keys: bytes = b"") -> bool:
        """Check the current screen before typing. Keep the keys pending if it cannot be read."""
        lines, ready = list[str](), False
        with suppress(api.PlaceError), anyio.move_on_after(self.timing.check):
            async with self.place.attach(self.terminal) as attachment:
                lines = lines_of(await attachment.read())
                if box_on(lines):
                    if keys:
                        await attachment.send(keys)
                    ready = True
        if lines:
            question, started = question_on(lines), self.started or ready
            if (question, started) != (self.screen, self.started):
                self.screen, self.started = question, started
                self._publish(datetime.now(UTC))
        return ready

    async def follow_rollout(self) -> None:
        while not self.finished:
            if (path := self.rollout) is None:
                await self.changed.wait()
                continue
            with anyio.CancelScope() as self.following:
                index = 0
                async for line in self.place.follow(path, from_start=True):
                    if (index := index + 1) > self.taken.get(path, 0):
                        self._take(path, [line])

    def _take(self, path: str, lines: list[bytes]) -> None:
        name = PurePosixPath(path).stem[-36:]
        for line in lines:
            index = self.taken.get(path, 0)
            self.taken[path] = index + 1
            self._entry(f"{name}:{index}", parse(line))
        self.heard = datetime.now(UTC)
        self._wake()

    def _entry(self, id: str, entry: dict[str, Any]) -> None:
        payload = entry.get("payload")
        if not isinstance(payload, dict):
            return
        at, kind = moment(entry.get("timestamp")), payload.get("type")
        match entry.get("type"), kind:
            case "event_msg", "task_started":
                self._publish(at, ("working", None))
            case "event_msg", "task_complete":
                self._finish(id, payload, at)
            case "event_msg", "turn_aborted":
                self._flush(None)
                self._publish(at, ("idle", None))
            case "event_msg", "item_completed" if isinstance(payload.get("item"), dict):
                self._item(id, payload["item"], at)
            case "response_item", str() if kind in TOOLS:
                self._call(id, kind, payload, at)
            case "response_item", str() if kind in RESULTS:
                self._result(id, payload, at)
            case "token_usage_record", _:
                self._usage(payload, at)

    def _add(self, event: ConversationEvent) -> None:
        if event.id not in self.ids:
            self.ids[event.id] = len(self.events_)
            self.events_.append(event)

    def _flush(self, reply: str | None) -> None:
        """Give the agent's events of a reply, once the reply's usage names it."""
        for event in self.pending:
            self._add(replace(event, reply=reply))
        self.pending.clear()

    def _item(self, id: str, item: dict[str, Any], at: datetime) -> None:
        if item.get("status") == "failed":
            self.failed.add(item.get("id"))
        if item.get("type") == "UserMessage" and (text := words(item.get("content")).strip()):
            self._flush(None)
            self._add(ConversationEvent(id, "person", at, text))
            self._publish(at, ("working", None))
        elif item.get("type") == "AgentMessage" and (text := words(item.get("content"))):
            self.pending.append(ConversationEvent(id, "assistant", at, text))

    def _call(self, id: str, kind: str, payload: dict[str, Any], at: datetime) -> None:
        tool = payload.get("name") if isinstance(payload.get("name"), str) else "shell"
        call = payload.get("call_id") if isinstance(payload.get("call_id"), str) else None
        text = tool_input(kind, payload)
        self.pending.append(ConversationEvent(id, "tool-call", at, text, None, tool, call))

    def _result(self, id: str, payload: dict[str, Any], at: datetime) -> None:
        self._flush(None)
        call, output = payload.get("call_id"), payload.get("output")
        error = call in self.failed or (isinstance(output, dict) and output.get("success") is False)
        call = call if isinstance(call, str) else None
        text = output_of(output)
        self._add(ConversationEvent(id, "tool-result", at, text, None, None, call, error))

    def _usage(self, payload: dict[str, Any], at: datetime) -> None:
        reply, model, usage = payload.get("response_id"), payload.get("model"), payload.get("usage")
        if not (isinstance(reply, str) and isinstance(model, str) and isinstance(usage, dict)):
            return
        names = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
        given, cached, written, output = (
            value if isinstance(value := usage.get(name), int) else 0 for name in names
        )
        fresh = max(0, given - cached - written)
        self.replies[reply] = Usage(reply, model, fresh, written, cached, output, at)
        self._flush(reply)

    def _finish(self, id: str, payload: dict[str, Any], at: datetime) -> None:
        """A turn's end: idle, or waiting for the person after a question or a failure,
        whose reason is shown as the agent's words."""
        self._flush(None)
        error = payload.get("error")
        reason = str(error.get("message") or "").strip() if isinstance(error, dict) else ""
        if reason:
            self._add(ConversationEvent(id, "assistant", at, reason))
        waiting = reason or asks(payload.get("last_agent_message"))
        self._publish(at, ("waiting", "question") if waiting else ("idle", None))

    async def _end(self) -> None:
        """Take the rest of the session file, then end the state and the events."""
        self.following.cancel()
        with suppress(FileNotFoundError):
            if (path := self.rollout) is not None:
                lines = (await self.place.read_file(path)).split(b"\n")[:-1]
                self._take(path, lines[self.taken.get(path, 0) :])
        self._flush(None)
        self.ended = self.finished = True
        self._publish(datetime.now(UTC))

    async def _type_held(self) -> None:
        """Type held messages in order, checking the composer before each paste and Enter."""
        async with self.typing:
            while self.held and not self.ended:
                if not self.drafted:
                    if not await self._look(pasted(self.held[0])):
                        return
                    self.drafted = True
                    await anyio.sleep(self.timing.paste)
                if not await self._look(b"\r"):
                    return
                self.held.pop(0)
                self.drafted, self.typed = False, self.typed + 1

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
        if self.rollout is None and not self.ended:
            with suppress(api.PlaceError):
                if await self._alive():
                    await self._find(now=True)
        return self.conversation_id

    def _begun(self) -> bool:
        return self.started or self.screen is not None or self.ended

    async def send(self, text: str) -> api.Delivery:
        await self._until(self._begun, self.timing.start)
        if self.ended:
            raise api.SessionEndedError("Codex has ended")
        working, waited = self.history[-1].activity == "working", bool(self.held)
        self.held.append(text)
        number = self.given = self.given + 1
        await self._type_held()
        return "delivered" if self.typed >= number and not (working or waited) else "queued"

    async def holds(self, text: str) -> bool | None:
        """True while the plugin holds it to type; Codex's file shows no message it holds."""
        return True if text.strip() in [held.strip() for held in self.held] else None

    async def stop(self) -> None:
        if self.history[-1].activity == "working":
            async with self.typing:
                await self._look(STOP)

    async def end(self) -> None:
        await self._until(self._begun, self.timing.start)
        if self.ended:
            return
        await self.stop()
        async with self.typing:
            if not self.drafted and await self._look(pasted(EXIT)):
                await anyio.sleep(self.timing.paste)
                sent = await self._look(b"\r")
            else:
                sent = False
            if not sent and not self.ended:
                raise api.HarnessError("Codex shows no message box for /exit; end its terminal")
        await self._until(lambda: self.ended, self.timing.end)
        if not self.ended:
            raise api.HarnessError(f"Codex did not end within {self.timing.end} seconds")


def setup(plugin: api.Plugin) -> None:
    codex = Codex()

    def read_catalog() -> None:
        codex.catalog = read_models()

    threading.Thread(target=read_catalog, name="codex-models", daemon=True).start()
    plugin.contribute(api.HARNESSES, codex)

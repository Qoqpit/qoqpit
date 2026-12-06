"""Codex in a terminal, followed through its rollout and its screen. See docs/harnesses.md."""

import json
import math
import runpy
import threading
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any

import anyio

import qoqpit.plugin_api as api
from qoqpit.plugin_api import Activity, AgentState, ConversationEvent, Place, Usage, WaitingFor

PROGRAM, ALONE = "codex", "--no-daemon"
CATALOG = runpy.run_path(str(Path(__file__).with_name("catalog.py")))
listed = CATALOG["listed"]
read_models = CATALOG["read_models"]
LOGIN = runpy.run_path(str(Path(__file__).with_name("login.py")))["LOGIN"]
TERMINAL = runpy.run_path(str(Path(__file__).with_name("terminal.py")))
lines_of: Callable[[bytes], list[str]] = TERMINAL["lines_of"]
question_on: Callable[[list[str]], WaitingFor | None] = TERMINAL["question_on"]
read_composer: Callable[[bytes, bytes], tuple[list[str], bool]] = TERMINAL["read_composer"]
guard_box: Callable[[bytes, list[str], api.WaitingInput], Awaitable[bool]] = TERMINAL["guard_box"]
can_type: Callable[[Place, str, float, api.WaitingInput], Awaitable[bool]] = TERMINAL["can_type"]
pasted: Callable[[str], bytes] = TERMINAL["pasted"]
toml_string: Callable[[str], str] = TERMINAL["toml_string"]
typed_text: Callable[[str], str] = TERMINAL["typed_text"]
ROLLOUT = runpy.run_path(str(Path(__file__).with_name("rollout.py")))
FIND: str = ROLLOUT["FIND"]
input_source: Callable[
    [Place, int | None, str | None, float], Awaitable[tuple[api.FileBoundary, bool, int] | None]
] = ROLLOUT["input_source"]
TOOLS: dict[str, str] = ROLLOUT["TOOLS"]
parse: Callable[[bytes], dict[str, Any]] = ROLLOUT["parse"]
moment: Callable[[object], datetime] = ROLLOUT["moment"]
words: Callable[[object], str] = ROLLOUT["words"]
tool_input: Callable[[str, dict[str, Any]], str] = ROLLOUT["tool_input"]
output_of: Callable[[object], str] = ROLLOUT["output_of"]
State = tuple[Activity, WaitingFor | None]
RESULTS = ("function_call_output", "custom_tool_call_output")
STOP, EXIT = b"\x1b", "/exit"
REFERENCE = "Your reference material is in {}; read files there when you need them."


@dataclass(frozen=True)
class Timing:
    """Waits in seconds. The poll interval and screen read timeout are independent."""

    check: float = 1.0
    read_timeout: float = 1.0
    quiet: float = 2.0
    find: float = 10.0
    start: float = 10.0
    paste: float = 0.3
    end: float = 10.0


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
            terminal=True, resume=True, reports_state=False, models=tuple(self.catalog), login=LOGIN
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
        self.rollout_opened = False
        self.old_bytes = 0
        self.taken, self.ids, self.replies = dict[str, int](), dict[str, int](), dict[str, Usage]()
        self.events_, self.pending = list[ConversationEvent](), list[ConversationEvent]()
        self.history, self.failed = [AgentState("idle", datetime.now(UTC))], set[object]()
        self.base: State = ("idle", None)
        self.screen: WaitingFor | None = None
        self.started = self.ended = self.finished = False
        self.heard = self.searched = datetime.min.replace(tzinfo=UTC)
        self.drafted = False
        self.input = api.InputConfirmation()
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
                if self.drafted:
                    await self._submit_draft_later()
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
        with suppress(ValueError, TypeError):
            path, earlier = json.loads(found.stdout)
            self._use_rollout(path, earlier)

    def _use_rollout(self, path: str, earlier: int, *, opened: bool = True) -> None:
        self.rollout_opened = opened
        if path != self.rollout:
            self.rollout, self.old_bytes = path, earlier
            self.conversation_id = PurePosixPath(path).stem[-36:]
            self.following.cancel()
            self._wake()

    def _looking(self) -> bool:
        quiet = datetime.now(UTC) - self.heard >= timedelta(seconds=self.timing.quiet)
        return not self.started or self.screen is not None or (self.base[0] == "working" and quiet)

    async def _look(
        self,
        keys: bytes = b"",
        before: Callable[[], Awaitable[bool]] | None = None,
        guard: api.WaitingInput | None = None,
    ) -> bool:
        lines, ready, limit = list[str](), False, self.timing.read_timeout
        with suppress(api.PlaceError), anyio.move_on_after(limit) as scope:
            async with self.place.attach(self.terminal) as attachment:
                screen = await attachment.read()
                lines, has_composer = read_composer(screen, keys)
                if guard is not None or has_composer:
                    scope.deadline, scope.shield = math.inf, True
                    if guard is not None:
                        has_composer = await guard_box(screen, lines, guard)
                    can_write = has_composer and (before is None or await before())
                    if can_write and guard is not None:
                        can_write = await can_type(self.place, self.terminal, limit, guard)
                    if can_write:
                        if keys:
                            await attachment.send(keys)
                        ready = True
        question = question_on(lines) if lines else self.screen
        if question != self.screen or (ready and not self.started):
            self.screen, self.started = question, self.started or ready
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
            self.input.read(path, line)
            activity: Activity = "idle" if self.input.offsets[path] <= self.old_bytes else "working"
            self._entry(f"{name}:{index}", parse(line), activity)
        self.heard = datetime.now(UTC)
        self._wake()

    def _entry(self, id: str, entry: dict[str, Any], activity: Activity) -> None:
        payload = entry.get("payload")
        if not isinstance(payload, dict):
            return
        at, kind = moment(entry.get("timestamp")), payload.get("type")
        match entry.get("type"), kind:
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
                self._call(id, kind, payload, at)
            case "response_item", str() if kind in RESULTS:
                self._result(id, payload, at)
            case "token_usage_record", _:
                self._usage(payload, at)

    def _add(self, event: ConversationEvent) -> None:
        if event.id not in self.ids:
            self.ids[event.id] = len(self.events_)
            self.events_.append(event)
            if event.kind == "person":
                self.input.observe(event.text)

    def _flush(self, reply: str | None) -> None:
        """Give the agent's events of a reply, once the reply's usage names it."""
        for event in self.pending:
            self._add(replace(event, reply=reply))
        self.pending.clear()

    def _item(self, id: str, item: dict[str, Any], at: datetime, activity: Activity) -> None:
        if item.get("status") == "failed":
            self.failed.add(item.get("id"))
        if item.get("type") == "UserMessage" and (text := words(item.get("content")).strip()):
            self._flush(None)
            self._add(ConversationEvent(id, "person", at, text, position=self.input.record))
            self._publish(at, (activity, None))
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
        waiting = reason or api.asks(payload.get("last_agent_message"))
        self._publish(at, ("waiting", "question") if waiting else ("idle", None))

    async def _end(self) -> None:
        """Take the rest of the session file, then end the state and the events."""
        self.following.cancel()
        await self.input_history()
        self._flush(None)
        self.ended = self.finished = True
        self._publish(datetime.now(UTC))

    async def input_history(self) -> list[ConversationEvent] | None:
        if self.rollout is None and self.conversation_id is not None:
            source = await input_source(
                self.place, self.pid, self.conversation_id, self.timing.find
            )
            if self.rollout is None and source is not None and (path := source[0].path) is not None:
                self._use_rollout(path, source[2], opened=source[1])
        with suppress(FileNotFoundError):
            if (path := self.rollout) is not None:
                lines = (await self.place.read_file(path)).split(b"\n")[:-1]
                self._take(path, lines[self.taken.get(path, 0) :])
                return list(self.events_)
        return None

    async def _before_paste(self, text: str) -> bool:
        resume = self.conversation_id if not self.rollout_opened else None
        if (source := await input_source(self.place, self.pid, resume, self.timing.find)) is None:
            return False
        boundary, opened, earlier = source
        if boundary.path is None and self.conversation_id is not None:
            return False
        if opened and boundary.path is not None:
            self._use_rollout(boundary.path, earlier)
        return self.input.mark(boundary, typed_text(text).strip())

    async def _prepare_paste(self, message: api.WaitingInput) -> bool:
        return await self._before_paste(message.text) and await self.input.start_paste(message)

    async def _submit_draft_later(self) -> None:
        async with self.typing:
            if self.drafted:
                try:
                    await self._submit_draft()
                except api.InputUncertainError:
                    self._add(api.uncertain_input_notice())
                    self._wake()

    async def _submit_draft(self) -> bool:
        message = self.input.attempt
        if message is None:
            return False
        try:
            if not await self._look(b"\r"):
                return False
        except api.InputUncertainError:
            self.drafted = False
            await message.unconfirmed()
            raise
        self.drafted = False
        message.state = "accepted"
        self.input.finish()
        return True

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
        return await self.try_input(api.WaitingInput(text)) or "queued"

    async def try_input(self, message: api.WaitingInput) -> api.Delivery | None:
        if message.changed is None:
            await self._until(self._begun, self.timing.start)
        async with self.typing:
            if self.ended:
                raise api.SessionEndedError("Codex has ended")
            if self.drafted or not await self.input.confirmed(self.place, self.timing.read_timeout):
                return None
            working = self.history[-1].activity == "working"
            try:
                before = partial(self._prepare_paste, message)
                guard = message if message.changed is not None else None
                ready = await self._look(pasted(message.text), before, guard)
            except api.InputUncertainError:
                await message.unconfirmed()
                raise
            if not ready:
                if message.state == "starting":
                    await message.unconfirmed()
                    raise api.InputUncertainError("tmux did not confirm the paste")
                self.input.finish()
                return None
            self.drafted = True
            await anyio.sleep(self.timing.paste)
            sent = await self._submit_draft()
            return "delivered" if sent and not working else "queued"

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
            if not self.drafted and not await self.input.confirmed(
                self.place, self.timing.read_timeout
            ):
                raise api.HarnessError("Confirm the pending input in the Codex terminal.")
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

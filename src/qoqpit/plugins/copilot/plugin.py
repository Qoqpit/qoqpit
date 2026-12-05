"""Copilot's terminal, session events and model catalog. See docs/harnesses.md."""

import asyncio
import json
import os
import re
import runpy
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, cast
from uuid import UUID, uuid4

import anyio

import qoqpit.plugin_api as api
from qoqpit.plugin_api import AgentState, ConversationEvent, Usage, WaitingFor

WRAPPER = Path(__file__).with_name("launch.py").read_bytes()
NATIVE = runpy.run_path(str(Path(__file__).with_name("native.py")))
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
COMPACT_PASTE = re.compile(r"\[Paste #\d+ - \d+ lines\]")
FORM_TOOLS = {"ask_user", "exit_plan_mode"}
STOP, CANCEL = b"\x03", b"\x1b"
WRAPPER_COMMAND = ("python3", "-I")
PASTE_WAIT = 0.3


def obj(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def string(value: object) -> str:
    return value if isinstance(value, str) else ""


def decode(line: bytes) -> dict[str, Any]:
    with suppress(ValueError):
        return obj(json.loads(line))
    return {}


def count(value: object) -> int:
    return max(0, value) if type(value) is int else 0


def moment(value: object) -> datetime | None:
    with suppress(ValueError):
        at = datetime.fromisoformat(string(value))
        return at if at.tzinfo is not None else None
    return None


def asks(text: str) -> bool:
    return text.rstrip().rstrip("*_`)\"'»").endswith("?")


class Screen(NamedTuple):
    draft: str | None = None
    working: bool = False
    waiting: WaitingFor | None = None
    tool_permission: bool = False


read_screen = cast(
    "Callable[[bytes], tuple[str | None, bool, WaitingFor | None, bool]]",
    runpy.run_path(str(Path(__file__).with_name("screen.py")))["screen_of"],
)


class Log:
    def __init__(self) -> None:
        self.seen: set[str] = set()
        self.events: list[ConversationEvent] = []
        self.ids: dict[str, int] = {}
        self.replies: dict[str, Usage] = {}
        self.turn, self.last, self.abort = "", "", ""
        self.working = False
        self.permissions: set[str] = set()
        self.cancelled: set[str] = set()
        self.questions: set[str] = set()

    def add(self, event: ConversationEvent) -> None:
        self.ids[event.id] = len(self.events)
        self.events.append(event)

    def take(self, raw: bytes) -> datetime | None:
        entry = decode(raw)
        id, kind = string(entry.get("id")), entry.get("type")
        if not id or id in self.seen or (at := moment(entry.get("timestamp"))) is None:
            return None
        self.seen.add(id)
        data = obj(entry.get("data"))
        if kind == "session.usage_record":
            self.usage(id, at, obj(data.get("usage")))
        if entry.get("agentId") or data.get("parentToolCallId"):
            return at
        self.activity(id, kind, data)
        self.words(id, kind, at, data)
        return at

    def usage(self, id: str, at: datetime, data: dict[str, Any]) -> None:
        if model := string(data.get("model")):
            total, read, written, output = (
                count(data.get(key))
                for key in ("inputTokens", "cacheReadTokens", "cacheWriteTokens", "outputTokens")
            )
            self.replies[id] = Usage(
                id, model, max(0, total - read - written), written, read, output, at
            )

    def activity(self, id: str, kind: object, data: dict[str, Any]) -> None:
        match kind:
            case "assistant.turn_start" | "user.message":
                self.turn, self.last, self.working = id, "", True
            case (
                "assistant.turn_end"
                | "assistant.idle"
                | "session.idle"
                | "session.resume"
                | "session.shutdown"
            ):
                self.working = False
                self.questions.clear()
                self.permissions.clear()
            case "permission.requested" if request := string(data.get("requestId")):
                self.permissions.add(request)
            case "permission.completed" if request := string(data.get("requestId")):
                self.permissions.discard(request)
                if obj(data.get("result")).get("kind") == "cancelled":
                    self.cancelled.add(request)
            case "abort" if data.get("reason") == "user_initiated":
                self.abort = self.turn
            case "human_response.recorded" | "tool.execution_complete":
                self.questions.discard(string(data.get("toolCallId")))

    def words(self, id: str, kind: object, at: datetime, data: dict[str, Any]) -> None:
        text = string(data.get("content"))
        match kind:
            case "user.message" if text:
                self.add(ConversationEvent(id, "person", at, text))
            case "assistant.message":
                reply = string(data.get("messageId")) or id
                if text:
                    self.last = text
                    self.add(ConversationEvent(id, "assistant", at, text, reply))
                self.requests(id, at, reply, data.get("toolRequests"))
            case "session.task_complete" if text := string(data.get("summary")):
                self.last = text
                self.add(ConversationEvent(id, "assistant", at, text))
            case "tool.execution_complete" if isinstance(call := data.get("toolCallId"), str):
                result, error = obj(data.get("result")), obj(data.get("error"))
                output = string(result.get("content")) or string(error.get("message"))
                self.add(
                    ConversationEvent(
                        id, "tool-result", at, output, call=call, error=data.get("success") is False
                    )
                )

    def requests(self, id: str, at: datetime, reply: str, value: object) -> None:
        for request in value if isinstance(value, list) else ():
            tool, call = (string(obj(request).get(key)) for key in ("name", "toolCallId"))
            if not (tool and call):
                continue
            if tool in FORM_TOOLS:
                self.questions.add(call)
            arguments = obj(request).get("arguments")
            text = json.dumps(arguments if arguments is not None else {}, ensure_ascii=False)
            self.add(ConversationEvent(f"{id}:{call}", "tool-call", at, text, reply, tool, call))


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
        self.held: list[str] = []
        self.drafted = self.draft_visible = False
        self.sent: str | None = None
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
        elif asks(self.log.last):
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

    def take(self, line: bytes) -> None:
        before = len(self.log.events)
        if (at := self.log.take(line)) is not None:
            if len(self.log.events) > before and self.log.events[before].kind == "person":
                text = self.log.events[before].text.strip()
                if text == self.sent:
                    self.sent = None
                elif self.drafted and text == self.held[0].strip():
                    self.release_draft()
            self.publish(at)

    async def follow(self) -> None:
        with self.following:
            while not self.ended:
                with suppress(api.PlaceError):
                    if (path := await self.locate()) is not None:
                        async for line in self.place.follow(path, from_start=True):
                            self.take(line)
                await anyio.sleep(self.harness.poll)

    async def watch(self) -> None:
        while not self.ended:
            with suppress(api.PlaceError):
                if not any(
                    t.name == self.terminal and t.alive for t in await self.place.terminals()
                ):
                    self.following.cancel()
                    with suppress(FileNotFoundError):
                        if (path := await self.locate()) is not None:
                            for line in (await self.place.read_file(path)).split(b"\n")[:-1]:
                                self.take(line)
                    self.ended = True
                    self.publish(datetime.now(UTC))
                    return
                async with self.typing, self.place.attach(self.terminal) as terminal:
                    await self.look(terminal)
                    try:
                        await self.flush(terminal)
                    except api.InputUncertainError:
                        self.log.add(api.uncertain_input_notice())
                        self.publish(datetime.now(UTC))
            await anyio.sleep(self.harness.poll)

    async def look(self, terminal: api.Attachment) -> Screen:
        self.screen = Screen(*read_screen(await terminal.read()))
        if self.drafted and self.screen.draft:
            self.draft_visible = True
        elif self.drafted and self.draft_visible and self.screen.draft == "":
            self.release_draft()
        self.publish(datetime.now(UTC))
        return self.screen

    def release_draft(self) -> str:
        self.drafted = self.draft_visible = False
        return self.held.pop(0)

    async def flush(self, terminal: api.Attachment) -> bool:
        if (
            not self.held
            or self.drafted
            or self.sent is not None
            or self.screen.draft != ""
            or self.screen.working
        ):
            return False
        if self.log.permissions or self.log.questions or self.history[-1].activity == "working":
            return False
        self.drafted = True
        await terminal.send(b"\x1b[200~" + self.held[0].encode() + b"\x1b[201~")
        await anyio.sleep(PASTE_WAIT)
        async with self.place.attach(self.terminal) as fresh:
            await self.look(fresh)
            return await self.submit(fresh)

    async def submit(self, terminal: api.Attachment) -> bool:
        draft = self.screen.draft
        if (
            not self.drafted
            or not draft
            or self.screen.working
            or self.log.working
            or self.log.permissions
            or self.log.questions
        ):
            return False
        if draft != self.held[0] or COMPACT_PASTE.search(draft):
            return False
        self.sent = self.release_draft().strip()
        await terminal.send(b"\r")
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
        async with self.typing:
            if self.ended:
                raise api.SessionEndedError("GitHub Copilot has ended")
            text = CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
            if not text.strip() or text.lstrip().startswith(("/", "!")) or text.strip() == "$":
                raise api.HarnessError("Use the Copilot terminal for commands.")
            self.held.append(text)
            if len(self.held) == 1:
                with suppress(api.PlaceError):
                    async with self.place.attach(self.terminal) as terminal:
                        await self.look(terminal)
                        if await self.flush(terminal):
                            return "delivered"
                        if self.drafted:
                            raise api.HarnessError(
                                "Review or clear the unconfirmed Copilot draft in its terminal."
                            )
            return "queued"

    async def holds(self, text: str) -> bool | None:
        return True if text in self.held else None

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

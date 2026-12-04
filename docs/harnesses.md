# Writing a harness plugin

A harness is the program an agent runs in. A harness plugin tells the kernel how to start that program in a place of work, and delivers what the kernel needs from it, the same way for every harness. Read [Writing a plugin](plugins.md) first: a harness plugin is a plugin with a module that contributes to `harnesses`.

## What a harness delivers

`Harness` and `HarnessSession` in `qoqpit.plugin_api` are the contract. A harness:

- **declares its capabilities** once: whether its agent runs in a terminal a person can attach to, whether it can resume a conversation, whether it reports its own state, and which models it offers;
- **launches** a session: `launch(request, place)` returns what to run in the place (a command, a folder, environment variables). Files the launch needs go into the place with `place.prepare(session, files)`, which returns the folder they are in. A session of a [kind of agent](agent-kinds.md) comes with the kind's instructions as text, `request.instructions`, and with `request.kind_folder`, a folder of the place the kernel prepared, holding the same instructions as `instructions.md` and the kind's reference material under `reference/`; the harness passes the instructions to its program and makes the reference material known to it in the program's own way. A resume brings the instructions the session started with. The launch also carries what the session's model source needs, in `request.source`: its `environment` and `secrets` go into the launch's environment and its `options` into the command. A harness never reads a source's settings. Without a source (`None`, the harness's own login), the model is one of the harness's own and any other is refused; with one, the model is one the source gives, taken as it is;
- **opens** a launched session: `open(running, place)` is an async context manager giving a `HarnessSession` with the agent's state, its conversation, its token use, a way to give it a message and a way to stop its turn.

Whatever the source, these rules hold, and the contract suite checks them:

- **State** is working, idle, waiting for the person (a question or a permission) or ended, with the moment it began. A turn that ends with a question to the person is waiting, even where the program itself calls it idle.
- **The conversation** is an ordered stream of events with stable ids: the person's message, the agent's words, a tool call (its input as JSON), a tool result. `events()` gives the history, then new events, with no duplicate and no gap; `events(after)` continues after an event. A session opened again, after the kernel restarts, gives the same events with the same ids.
- **Usage** is counted once per reply, whatever number of times the program reports it: one `Usage` per reply, keyed by an id that stays the same on every reading, with the newest counts of that reply rather than their sum, the model named in the reply itself, and the reply's time in `at` when the program records it. Fresh input, cache writes and cache reads are kept apart, since each has its own price; the input the person sees is their sum (`Usage.input`). The kernel reads `usage()` when it opens a session, on each change of state and about once a second while the agent works, so a repeated call should be cheap. Its `model` is the model the reply itself names, exactly as named: the kernel prices that model and warns the person when it is not the one asked for, counting only that model's dated id (`<model>-20261001`) as the same.
- **A message** to an agent that is working is `queued`, otherwise `delivered`. The person's message appears in the conversation once, when the agent takes it, even where the program also records that it queued it. Messages are taken in the order they were given, each as its own `person` event whose text is the text given, whole, with at most the spaces at its ends changed: two identical messages are two events, and a program's abbreviation of a long paste is expanded. The kernel tells who sent a message by this order and text, since a terminal does not tell whether the person or the harness typed it.
- **What it holds:** `holds(text)` tells whether the harness holds a message it was given and its agent has yet to take: `True` when its own records show it waiting, `False` only when it is sure it does not hold it, `None` when it cannot tell. The kernel asks after a restart cut the giving of a message short, and gives the message again unless it is held; a message given twice carries the same id in its text, so the agent tells the copy, and a lost one cannot be told at all.
- **Stopping** ends the current turn; it does nothing when the agent is not working.
- **Ending** ends the agent's program and returns once it has ended; it does nothing once it has. The kernel ends an agent that runs in a terminal by ending the terminal, so `end` matters most to a harness without one, which the kernel opens again to end it when it does not follow it.

The kernel's sessions run each launch as a terminal of the place, named after the session, when the harness declares a terminal, and open the session with that terminal's name in `Running.terminal`; after a restart they open it again with the same launch. A harness reaches its place only through `Place`. Nothing outside harness plugins names a harness.

## Where a harness takes things from

Each harness chooses its source for each thing; most combine two.

- **A terminal and the program's own files.** The program runs in a terminal of the place and writes its conversation to files; the harness follows them with `place.follow` and types into the terminal through `place.attach`. Choose it for an interactive program a person may want to attach to. Every program writes its files differently, and the obvious file is often the wrong one: find the conversation from the session's own id (fixed at launch, or found from the terminal's process, `TerminalInfo.pid`), never by taking the newest file.
- **The program's own reports (hooks).** The program calls a hook on each change of state; the hook writes a line into a file of the launch's folder, which the harness follows. It is the quickest and most reliable source of state, but it does not carry the conversation, so it goes with the files above. Declare `reports_state=True`.
- **An agent control protocol**, such as the Agent Client Protocol: the program speaks structured messages and has no terminal. Declare `terminal=False`; nothing in the kernel requires a terminal. Places do not yet offer a process with pipes, which such a harness needs to run its program.

## An example: an agent that keeps a log

The agent in this example is a program, `log-agent`, that runs in a terminal and writes each event as one JSON line to the log named by `--log`: `person`, `assistant`, `tool-call` and `tool-result` lines for the conversation, `permission`, `idle` and `ended` lines for its state, and a `queued` line when it notes a message typed while it works. The harness follows the log and types into the terminal.

```toml log-agent/plugin.toml
id = "log-agent"
name = "Log agent"
version = "0.1.0"
api = "v1"
description = "The harness of an agent that keeps its log as JSON lines."
module = "plugin.py"

[contributes.harnesses]
```

```python log-agent/plugin.py
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import anyio

from qoqpit.plugin_api import (
    HARNESSES,
    Activity,
    AgentState,
    Capabilities,
    ConversationEvent,
    Delivery,
    EventKind,
    Launch,
    LaunchRequest,
    Model,
    Place,
    Plugin,
    Running,
    SessionEndedError,
    SourceLaunch,
    Usage,
    WaitingFor,
)

CAPABILITIES = Capabilities(
    terminal=True,
    resume=True,
    reports_state=False,
    models=(Model("small", "Small"), Model("large", "Large")),
)
EVENTS: dict[str, EventKind] = {
    "person": "person",
    "assistant": "assistant",
    "tool-call": "tool-call",
    "tool-result": "tool-result",
}
ESCAPE = b"\x1b"


def log_path(folder: str, conversation: str) -> str:
    return f"{folder}/.log-agent/{conversation}.jsonl"


class LogAgentSession:
    """Reads the agent's log; types into its terminal."""

    def __init__(self, running: Running, place: Place) -> None:
        self._running, self._place = running, place
        self._conversation = running.launch.conversation or running.session
        self._events: list[ConversationEvent] = []
        self._states = [AgentState("idle", datetime.now(UTC))]
        self._usage: dict[str, Usage] = {}
        self._queued: list[str] = []
        self._asked = False
        self._changed = anyio.Event()

    async def read_log(self) -> None:
        path = log_path(self._running.launch.folder, self._conversation)
        async for line in self._place.follow(path, from_start=True):
            self._read(json.loads(line))
            self._changed.set()
            self._changed = anyio.Event()

    def _read(self, entry: dict[str, Any]) -> None:
        at = datetime.fromisoformat(entry["at"])
        kind = entry["type"]
        if kind in EVENTS:
            self._events.append(
                ConversationEvent(
                    entry["id"],
                    EVENTS[kind],
                    at,
                    entry["text"],
                    entry.get("reply"),
                    entry.get("tool"),
                    entry.get("call"),
                    entry.get("error", False),
                )
            )
        if "usage" in entry:
            self._usage[entry["reply"]] = Usage(entry["reply"], **entry["usage"])
        if kind == "queued":
            self._queued.append(entry["text"])
        elif kind == "person" and entry["text"] in self._queued:
            self._queued.remove(entry["text"])
        if kind == "assistant":
            self._asked = entry["text"].rstrip().endswith("?")
        elif kind in ("person", "tool-result"):
            self._become("working", at)
        elif kind == "permission":
            self._become("waiting", at, "permission")
        elif kind == "idle":
            self._become(*(("waiting", at, "question") if self._asked else ("idle", at)))
        elif kind == "ended":
            self._become("ended", at)

    def _become(
        self, activity: Activity, at: datetime, waiting_for: WaitingFor | None = None
    ) -> None:
        if activity == "working":
            self._asked = False
        last = self._states[-1]
        if (last.activity, last.waiting_for) != (activity, waiting_for):
            self._states.append(AgentState(activity, at, waiting_for))

    async def _follow[T](self, items: list[T], start: int) -> AsyncIterator[T]:
        index = start
        while True:
            while index < len(items):
                yield items[index]
                index += 1
            if self._states[-1].activity == "ended":
                return
            await self._changed.wait()

    async def state(self) -> AgentState:
        return self._states[-1]

    def states(self) -> AsyncIterator[AgentState]:
        return self._follow(self._states, len(self._states) - 1)

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        ids = [event.id for event in self._events]
        if after is not None and after not in ids:
            raise ValueError(f"no event {after!r}")
        return self._follow(self._events, 0 if after is None else ids.index(after) + 1)

    async def usage(self) -> list[Usage]:
        return list(self._usage.values())

    async def conversation(self) -> str | None:
        return self._conversation

    async def send(self, text: str) -> Delivery:
        activity = self._states[-1].activity
        if activity == "ended":
            raise SessionEndedError(self._running.session)
        await self._type(text.encode() + b"\r")
        return "queued" if activity == "working" else "delivered"

    async def holds(self, text: str) -> bool | None:
        # The log notes what waits; it never shows that a message was not typed.
        return True if text in self._queued else None

    async def stop(self) -> None:
        if self._states[-1].activity == "working":
            await self._type(ESCAPE)

    async def end(self) -> None:
        if self._states[-1].activity != "ended":
            await self._type(b"/quit\r")
            async for state in self.states():
                if state.activity == "ended":
                    return

    async def _type(self, data: bytes) -> None:
        async with self._place.attach(self._running.terminal or self._running.session) as terminal:
            await terminal.send(data)


@dataclass(frozen=True)
class LogAgent:
    id: str = "log-agent"
    name: str = "Log agent"
    capabilities: Capabilities = CAPABILITIES

    async def launch(self, request: LaunchRequest, place: Place) -> Launch:
        offered = {m.id for m in CAPABILITIES.models}
        if request.source is None and request.model not in {None, *offered}:
            raise ValueError(f"log-agent offers no model {request.model!r}")
        source = request.source or SourceLaunch()
        conversation = request.resume or request.session
        command = ["log-agent", *source.options, "--log", log_path(request.folder, conversation)]
        if request.model is not None:
            command += ["--model", request.model]
        if request.kind_folder is not None:
            command += ["--instructions", f"{request.kind_folder}/instructions.md"]
            command += ["--reference", f"{request.kind_folder}/reference"]
        environment = {**source.environment, **source.secrets}
        return Launch(command, request.folder, environment, conversation)

    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[LogAgentSession]:
        session = LogAgentSession(running, place)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(session.read_log)
            yield session
            tasks.cancel_scope.cancel()


def setup(plugin: Plugin) -> None:
    plugin.contribute(HARNESSES, LogAgent())
```

A harness of a real program does the same with that program's own files, reports or protocol.

## A real program: Claude Code

The built-in `claude-code` plugin is the harness of Claude Code. What it does, and what Claude Code taught, as seen on version 2.1.337:

- **The conversation is fixed at launch.** A new session runs `claude --session-id <id>`, the id derived from the session's own, so a launch made again names the same conversation; a resume runs `claude --resume <id>`, which keeps the id. Claude Code writes the transcript to `<configuration>/projects/<folder, each character but letters and digits made "-">/<id>.jsonl`, `~/.claude` unless `CLAUDE_CONFIG_DIR` says otherwise. The plugin takes the path from the hooks rather than building it, and it follows a new transcript when `/clear` begins another conversation. A session opened again after the kernel restarts reads its launch's whole `state.jsonl`, as its program may still run; a launch made again, to resume a session whose program ended, keeps of the earlier one only the transcript it followed and when it last heard from it, so the conversation and usage read the same and the state is that of the new program.
- **Hooks for one launch, and the person's settings untouched.** `--settings <file>` adds the launch's hooks to the person's own: lists such as hooks are merged, and no file of the person's is written. The hook is a small script in the launch's folder (`python3` in the place); it appends a line per event to `state.jsonl` there and prints nothing, since Claude Code gives the agent what some hooks print.
- **What each event means.** `UserPromptSubmit` and `PreToolUse` are working; `PermissionRequest` is waiting for a permission, and `AskUserQuestion`'s `PreToolUse` waiting for an answer; `Stop` is idle, or waiting for the person when its last words end with a question; `StopFailure` is idle; `SessionEnd` is the end, but for the reasons `clear` and `resume`, after which the program goes on. `UserPromptSubmit` comes when a message is typed, even while the agent works and queues it; messages queued until the end of a turn are then taken with no hook at all, so a new person's entry in the transcript, later than the last hook, means working again. Esc runs no hook; the transcript records `[Request interrupted by user]`. For a turn that ends in some other way without a hook, Claude Code's own status, `<configuration>/sessions/<pid>.json`, says `idle`.
- **The transcript.** One `user` entry per message the agent takes, its content a string, also for each of several messages queued at once, two equal ones included. A message typed during a tool call is instead an `attachment` of type `queued_command`. The `queue-operation` entries (`enqueue`, `dequeue`, `remove`) only note the queue and are no events; `holds` answers from them: an `enqueue` since Claude Code's latest `SessionStart`, with no `dequeue` (which takes the oldest), `remove`, `user` entry or `queued_command` of its text since, is a message Claude Code still holds. An operation of another name leaves nothing known held, and a queue noted before the latest start went with the program that held it. A reply is several `assistant` entries with one `message.id`, a block each, each with the reply's usage so far: count the newest. Replies of the model `<synthetic>` used no tokens; `isSidechain` entries are a side task's, `isMeta` and `<command-name>` entries are not the person's words. A long paste is stored inside `<pasted_content id="…">` tags, and the person's own text that looks like the tag is escaped (`<\pasted_content`); a short paste of several lines is stored as typed. Nothing in an entry tells a message the plugin typed from one the person typed in the terminal: only order and time do.
- **Questions in the terminal are never answered.** In a folder Claude Code has not been told to trust, it asks whether to trust it before any hook runs and before any transcript or status file exists, so the plugin reads that question off the screen, from its footer (`Enter to confirm`, `Esc to cancel`), and reports it as waiting for a permission; other start-up questions, such as a changed default, are waiting for an answer. A key typed into such a question answers it, so a message given meanwhile is held, and typed once the question is gone. `--add-dir <folder>` asks the same trust question at every launch, so a kind's reference material is named in the instructions (`--append-system-prompt`) and made readable with a permission rule of the launch's settings, `Read(//<folder>/**)`, without a question; the instructions given at the start are kept with the conversation and reach a resumed session too.
- **A model source.** Without one, Claude Code runs with its own login and model, and a model named for the launch is refused, since the plugin offers no models of its own. With one, the source's options come before the plugin's arguments, the model is `--model <id>`, and the source's environment and secrets are the launch's environment. The endpoint source reaches a gateway when its variables are the ones Claude Code reads: `ANTHROPIC_BASE_URL` for the address, and `ANTHROPIC_AUTH_TOKEN`, or `ANTHROPIC_API_KEY` for a gateway that reads the `x-api-key` header, for the key.
- **Typing.** A message of one line is typed, then Enter; one of several lines is a bracketed paste, then Enter, since a newline typed alone would send it in parts.

The plugin's tests play its contract driver as Claude Code writes its hooks' events and its transcript, read a transcript made by hand in Claude Code's shapes (`tests/fixtures/claude-code/`, with the usage counted by hand), and run a stand-in for Claude Code on the local place (`tests/claude_stand_in.py`).

## Testing a harness

Every harness passes the same contract suite, `HarnessContract` in `qoqpit.testing.harnesses`. Name your harness, and a driver: the suite tells the driver what the agent does, in steps (`Takes`, `Says`, `Asks`, `Calls`, `AsksPermission`, `Returns`, `Finishes`, `Interrupted`, `Ends`, in `qoqpit.testing.fake_harness`), and the driver writes into the place what the real program would write. The driver also says what the agent was given, `received()`, and how many times it was told to stop, `stops()`. The place is a `FakePlace` unless you name another.

```python
import pytest

from qoqpit.plugin_api import Harness, Place
from qoqpit.testing.harnesses import Drive, HarnessContract


class TestLogAgent(HarnessContract):
    @pytest.fixture
    def harness(self) -> Harness:
        return LogAgent()

    @pytest.fixture
    def drive(self, harness: Harness, place: Place) -> Drive:
        return lambda running: LogDriver(place, running)
```

`tests/contracts/test_harnesses.py` runs it for this example; its `LogDriver` is a driver to copy.

Code built on harnesses, such as sessions or chat, is tested with `FakeHarness`, which needs no terminal and no real agent. A test plays steps on its session (`harness.session(id).play(...)`), or gives it an `answer`, the steps it plays by itself for every message it takes.

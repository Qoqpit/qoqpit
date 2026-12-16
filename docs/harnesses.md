# Writing a harness plugin

A harness is the program an agent runs in. A harness plugin tells the kernel how to start that program in a place of work, and delivers what the kernel needs from it, the same way for every harness. Read [Writing a plugin](plugins.md) first: a harness plugin is a plugin with a module that contributes to `harnesses`.

## What a harness delivers

`Harness` and `HarnessSession` in `qoqpit.plugin_api` are the contract. A harness:

- **declares its capabilities** once: whether its agent runs in a terminal a person can attach to, whether it can resume a conversation, whether it reports its own state, and which models it offers. A harness whose models depend on the computer and the account declares a `ModelReader` instead (`Capabilities.model_reader`, see [Models read in the place](#models-read-in-the-place));
- **launches** a session: `launch(request, place)` returns what to run in the place (a command, a folder, environment variables). Files the launch needs go into the place with `place.prepare(session, files)`, which returns the folder they are in. The harness passes on all of `request.instructions`, which can include a [kind's text](agent-kinds.md) and guidance added by the kernel. For a session of a kind, or one given [skills](plugins.md#a-skill-by-files), `request.kind_folder` holds the same text as `instructions.md` and any reference material under `reference/`, a skill's under `reference/skills/<id>/`, which the harness makes known to its program in its own way. A session without a kind can receive instructions as text. A resume brings the instructions the session started with. The launch also carries what the session's model source needs, in `request.source`: its `environment` and `secrets` go into the launch's environment and its `options` into the command. A harness never reads a source's settings. Without a source (`None`, the harness's own login), the model is one of the harness's own and any other is refused, by the harness or, for models read in the place, by the kernel before the launch; with one, the model is one the source gives, taken as it is;
- **opens** a launched session: `open(running, place)` is an async context manager giving a `HarnessSession` with the agent's state, its conversation, its token use, a way to give it a message and a way to stop its turn.

Whatever the source, these rules hold, and the contract suite checks them:

- **State** is working, idle, waiting for the person (a question, a permission, or a login: `login` while the program says it is not signed in) or ended, with the moment it began. A turn that ends with a question to the person is waiting, even where the program itself calls it idle. A wait may carry a `reason` the page shows: for a login, where to sign in, in the place's name and the program's own way (`Sign in on <place>: run /login in its terminal`), and that messages sent meanwhile wait until then.
- **A question** the agent waits on is in the state (`AgentState.question`) when the harness knows it from the program's own record or from the whole question on its screen, never from a part of it: what it asks, for a permission what the agent wants to do, the agent's own choices in their words and order, and whether it takes the person's words. A choice that allows more than what is asked (`always`, `don't ask again`, `for the rest of the session`) is marked `wider`. Each showing of a question has an id of its own. A wait the harness cannot read in whole has no question, and the person answers it in the terminal. A session that answers implements `AnsweringSession.answer(question, choice, text)`: it reads the question again and types the harness's keys only when the question of that id is still the one shown, once; otherwise it raises `QuestionChangedError` having typed nothing. A harness that reads its questions off the screen gives its `HarnessHistory` a reader that returns a `Found`, the question with its keys, and takes `ScreenQuestions` for the answer, which reads the screen again, whole and in a view of its own, before each further key of an answer and sends nothing more once another question shows. Before the key that sends the person's words, the `Found`'s `entered` must read exactly those words in the question's own field off the whole screen; otherwise that key is not pressed, `WordsUnsentError` says the words wait typed in the terminal, and the person finishes or clears them there; the chat does not type them again. A screen question whose `Found` has no `entered` takes no words from the chat: it is published without `typed`, and its choices stay. The kernel publishes it as `kernel.sessions.answer`, says in the chat whether the question was answered from the chat or answered or dismissed outside it, and holds the person's messages while a question shows. The harness never answers by itself, but for the start questions below on a consented Start.
- **The conversation** is an ordered stream of events with stable ids: the person's message, the agent's words, a tool call (its input as JSON), a tool result. `events()` gives the history, then new events, with no duplicate and no gap; `events(after)` continues after an event. A session opened again, after the kernel restarts, gives the same events with the same ids. The pictures the person sent with a message, and those a tool result gave the agent (a screenshot it read), go in the event's `images`, each an `EventImage` of its type (PNG, JPEG, GIF or WebP) and its bytes, as the program's own record holds them: `event_image(mime, base64)` and `addressed_image(data_address)` read them and leave out any other type. The kernel keeps them beside the conversation and the page shows them as thumbnails.
- **Usage** is counted once per reply, whatever number of times the program reports it: one `Usage` per reply, keyed by an id that stays the same on every reading, with the newest counts of that reply rather than their sum, the model named in the reply itself, and the reply's time in `at` when the program records it. Fresh input, cache writes and cache reads are kept apart, since each has its own price; the input the person sees is their sum (`Usage.input`). A harness may report `cache_write_1h` as the part of `cache_write` with a known one-hour lifetime. The kernel reads `usage()` when it opens a session, on each change of state and about once a second while the agent works. A harness session with `background_usage_interval` also gets read at that interval while its main conversation is idle or waiting, so a repeated call should be cheap. The kernel prices the reply's `model` exactly as named. It uses replies in the main conversation to warn when the answering model differs from the one requested, counting a dated id (`<model>-20261001`) and a cloud's id of it (`eu.anthropic.<model>`) as the same. A reply marked `is_subagent` contributes to spending without changing the model shown for the main conversation. A reply also names its reasoning `effort` when the program's own record gives it, as the program spells it (`high`, `xhigh`); the kernel keeps the effort of the newest reply in the main conversation with its model, and the page shows them together in the model chip of the session's message field. Where the record names none, `effort` is `None`: never a default or the setting the person last chose.
- **A message** appears in the conversation when the agent takes it. Each turn has its own `person` event with the full text, including when two messages have identical text. A transcript that expands an abbreviated paste reports the expanded text. The kernel attributes a turn to a saved terminal attempt by its text and transcript position.
- **Stopping** ends the current turn; it does nothing when the agent is not working.
- **Ending** ends the agent's program and returns once it has ended; it does nothing once it has. The kernel ends an agent that runs in a terminal by ending the terminal, so `end` matters most to a harness without one, which the kernel opens again to end it when it does not follow it.

The kernel's sessions run each launch as a terminal of the place, named after the session, when the harness declares a terminal, and open the session with that terminal's name in `Running.terminal`; after a restart they open it again with the same launch. A harness reaches its place only through `Place`. Nothing outside harness plugins names a harness.

A harness can implement `TerminalInputSession` to use the kernel's durable queue. `try_input` takes one `WaitingInput`. Return `None` when the program cannot take input yet and no keys have been sent. Call `begin_paste` with the transcript boundary before the first key and proceed only if it returns true. Mark a confirmed Enter as `accepted`. When the program says it took none of an attempt, as a program that is not signed in says of a message, call `not_taken`: the message waits again in the kernel's queue and is typed anew once `try_input` lets it. When acceptance is uncertain, call `unconfirmed` and preserve the terminal draft until the transcript settles it or the person removes the message. A person turn after the paste with other text settles it too: the box was sent without the message, which no longer holds the queue and shows as not delivered. `InputConfirmation.observe` stops awaiting such an attempt. Give `InputPosition` on user turns and implement `input_history` so the kernel can settle records written while it was away. Return `None` if the transcript cannot be read yet. After launching a replacement agent, the kernel checks its earlier Broker offers before dispatch resumes. A harness with a native acceptance record may also implement `InputEventsSession`. Its `input-accepted` events carry the typed text and position without being shown as turns. Existing harnesses can continue using `send(text)`.

## Where a harness takes things from

Each harness chooses its source for each thing; most combine two.

- **A terminal and the program's own files.** The program runs in a terminal of the place and writes its conversation to files; the harness follows them with `place.follow` and types into the terminal through `place.attach`. Choose it for an interactive program a person may want to attach to. Every program writes its files differently, and the obvious file is often the wrong one: find the conversation from the session's own id (fixed at launch, or found from the terminal's process, `TerminalInfo.pid`), never by taking the newest file.
- **The program's own reports (hooks).** The program calls a hook on each change of state; the hook writes a line into a file of the launch's folder, which the harness follows. It is the quickest and most reliable source of state, but it does not carry the conversation, so it goes with the files above. Declare `reports_state=True`.
- **An agent control protocol**, such as the Agent Client Protocol: the program speaks structured messages and has no terminal. Declare `terminal=False`; nothing in the kernel requires a terminal. Places do not yet offer a process with pipes, which such a harness needs to run its program.

## Carrying a harness login

A terminal harness can declare `Capabilities.login` with a `Login` probe and
an optional transfer. The noninteractive probe returns 0 for an existing
login, 1 for a definite absence, or 3 for a configuration that cannot
receive a login it needs. Status 4 keeps the harness's configured native
authentication path. Other statuses indicate an inconclusive check.
It runs in the launch folder under the place's own account and returns no
credential contents. Use a status check that neither signs in nor refreshes
an account. When there is no portable login, the transfer raises
`HarnessError` with a reason safe to show in a session error.

`LoginTransfer` carries a private environment, files or both. Its relative
files are staged in a private launch directory. An optional installer runs
before the terminal starts. It rechecks the native login, installs without
replacing an existing file, and checks that the harness can use its login.
If the native configuration takes over during preparation, the installer
can return 4 to keep it.
The kernel removes the staging directory after the installer runs.
Without an installer, the kernel adds the environment only after checking
the place's login again just before launch, and removes the handover file
before the harness runs. In installer arguments and environment values,
`{files}` points to the transfer's staged files. A remote place declares
`LoginPlace.receives_login` when its own private connection can carry login
material. Ordinary local starts use the harness directly.

## Its mark in the page

The page marks each session's row, and the chosen session's head, with its harness: its mark alone for a session whose kind names no icon, else on the corner of its kind's icon, and gives the harness's name in the tooltip. The same mark stands for the harness in the New session form's agent cards and the Switch agent menu. A harness gives its mark with a `mark` attribute (`MarkedHarness` in `qoqpit.plugin_api`): the path of an SVG drawing among its plugin's static files (`static` in the manifest), which the page draws in the colour of the text, at the size of a kind's icon alone and at 9 pixels on a corner, so a simple line or solid shape on a square reads best. A harness without one, or whose mark is not an SVG file among its static files, is marked with the letters of its name on the corner of the plain icon: the first letter of each of its first two words. `kernel.harnesses.list` gives where the kernel serves the mark, as `mark`.

A program's logo belongs to its owner. Give it as the mark only where the owner's rules allow it to be drawn this way, in the text's colour and at that size; otherwise give none. The built-in harnesses give their programs' logos as the Ona cockpit draws them, one solid shape each from Simple Icons (CC0), in `static/mark.svg` of their plugins.

## What it finds on this computer

Settings → Set-up has a line for each harness. A harness gives it with `check_setup()` (`CheckedHarness` in `qoqpit.plugin_api`), which returns a `HarnessSetup`: whether its program is `installed`, its `version`, whether a `login` is set up on this computer and the `trace` that shows it, the reason in `unknown` where either cannot be told for free, a `problem` when what was found cannot run, and in words how to `install` it and `sign_in`, with a `help` address; `with_login(found, (login, words))` fills in what a login check gave. It learns only what costs nothing on the kernel's computer: `find_program(name)` finds the program on the kernel's `PATH` and its version in its path or the `package.json` of its package, running nothing, and a login set up is a variable set or a credentials file present, never read. That is a fact of the configuration: whether the login is still valid is never checked, and the line says so. It calls no model, runs no program, which could ask or sign in, and opens no connection. The kernel words the line alike for every harness: ready when installed with a login set up (its validity not checked), missing when not installed or no login is set up, broken with a problem, unknown otherwise, and for a harness without `check_setup`. The warning sign by Settings lists a broken one.

- **Claude Code**: `claude`, its version from the folder its installer keeps it in (`versions/2.1.337`) or from its package; a login set up by `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN`, or by `.credentials.json` in its configuration folder. On a Mac it keeps its login in the Keychain, so a file there proves nothing, and with a cloud's own account (`CLAUDE_CODE_USE_BEDROCK` and the like) only a session can tell, so both are unknown.
- **Codex**: `codex`, its version from its package; a login set up by `auth.json` in its home. When its settings choose the system's keyring (`cli_auth_credentials_store` `keyring`, or `auto`, which prefers it), it is unknown, and an `auth.json` beside it, which may be old, proves nothing.
- **GitHub Copilot**: `copilot`, its version from its package; a login set up by `COPILOT_GITHUB_TOKEN`, and none without its `config.json`. A login it signed in itself is kept in the system's keychain or that file, which is not read, so it is unknown.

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
        if request.instructions is not None:
            folder = request.kind_folder or await place.prepare(
                request.session, {"instructions.md": request.instructions.encode()}
            )
            command += ["--instructions", f"{folder}/instructions.md"]
        if request.kind_folder is not None:
            reference = f"{request.kind_folder}/reference"
            if not (await place.run(["test", "-d", reference], 10)).exit_code:
                command += ["--reference", reference]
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

## Models read in the place

Some programs offer other models on each computer and account: those of the person's subscription, or of their settings. Such a harness declares no models and gives a `ModelReader`: a command the kernel runs in the place, and a function that turns what the command prints into `Model`s. The command runs in an empty folder of its own, with no terminal, and must call no model, ask nothing and leave no default, trust decision or conversation behind. The function raises `ValueError` with one line for an answer it cannot read; a command that ends with another code than 0 gives its last line of standard error as the reason. A `Model` may name in `resolved` the model the replies name for its id, such as an alias's model, so that the warning of another model answering compares the replies with it.

The kernel reads the models for the own login of each harness, place and account (`kernel/harness_models.py`) when `kernel.modelSources.list` asks for them, keeps them for an hour (a failed reading for a minute) and reads them again when the call says `fresh`. Readings asked for together share one. For `runInProot` the command runs in PRoot with a home of its own, as a session in PRoot does, so the list is the one that account has. While the models cannot be read, the own source offers only the harness's default model, with the reason in `modelsReason`, and a session asked to start with another model is refused with that reason. `kernel.harnesses.list` says `readsModels` for such a harness, with no models. A session keeps the id it started with, and a resume starts it the same way without reading the models again.

## Starting a session with choices

A harness whose program takes a reasoning effort, a permission mode or an auto-compact size when it starts declares `Capabilities.start`, a `StartChoices` (`kernel/start_choices.py`): the `program`, the `efforts` offered while the model is not known (a `Model` lists its own), the `permission_modes`, each a `PermissionMode` with an id, a name and a plain note of what the agent may do in it, `unattended` where it acts without asking, the `compact` sizes, the `permission_default`, a mode in which the agent acts without asking, and the `compact_default`, the size a new session starts with where neither the person nor the settings name one. Its `options(start)` gives the program's own start options for a `Start`, for that session only; no choice gives no option, so a session started with nothing named starts as the program would by itself, and a permission mode that asks, as the program does by itself, may give none either. `LaunchRequest` carries `effort`, `permission_mode` and `compact`, and the launch adds those options to its command. A mode in which the program asks a question before it starts is offered only where the plugin answers that question itself, and no option that saves a default for the program's new sessions is used.

The kernel checks a choice against what the harness and the chosen model take, keeps it in the session's record (`effort`, `permissionMode`, `compact`) and starts a restart or a resume the same way; an effort or size changed later for the session (see below) is the one it resumes with. Each harness's defaults are Qoqpit's own (`kernel/session_defaults.py`, `kernel.sessionDefaults.list` and `kernel.sessionDefaults.set`): a model source, a model, an effort, a permission mode and an auto-compact size, which a new session takes where its request names none. Until the person picks a permission mode in Settings → Default sessions, a harness's is its `permission_default` (`permissionDefault` in `kernel.sessionDefaults.list`), and the page offers no `Default` beside the modes; likewise an auto-compact size they do not keep is the harness's `compact_default` (`compactDefault`), offered with no `Default` beside it. A session already running keeps the mode it started in, through a restart or a resume; one kept with no mode, such as one started before its harness named a default, resumes in the harness's default and keeps it from then on, and its fork or side chat starts in it. `kernel.harnesses.list` gives each harness's `start` so that the page offers only these.

- **Claude Code** takes `--effort`, `--permission-mode` (Manual, Accept edits, Plan, Don't ask, Auto, acting without asking with a safety check, and Bypass permissions, the default, with no checks at all) and `--autocompact` (Auto, 100k to 900k and 1m), 400k where nothing names one, as the Ona cockpit starts Claude Code. Claude Code asks to accept bypass permissions at the start until `~/.claude.json` keeps `bypassPermissionsModeAccepted`; the plugin accepts it (`bypass.py`), as the Ona cockpit does: on the whole question, read twice alike, it moves the mark to `Yes, I accept` with Down and presses Enter only once that choice is marked, at most 8 keys, and none once anybody has typed in the terminal.
- **Codex** takes `-c model_reasoning_effort=...`, and `--sandbox` with `--ask-for-approval on-request` for Read only and Auto, `--sandbox danger-full-access --ask-for-approval never` for Full access, the default and Codex's own Full Access preset, `--sandbox workspace-write --ask-for-approval never` for Never ask, and `--dangerously-bypass-approvals-and-sandbox` for Bypass; the last three act without asking; and `-c model_auto_compact_token_limit=...` (100k to 500k and 1m), 350k where nothing names one, the Ona cockpit's. Codex compacts at nine tenths of its window where that comes first.
- **GitHub Copilot** takes `--reasoning-effort`, and Ask (no option), `--allow-all-tools` or `--allow-all`, the default; the last two act without asking. It takes no auto-compact size and compacts at four fifths of its window, as the Ona cockpit leaves it.

## Changing a running session

A harness whose program can change a running session's model, reasoning effort or auto-compact window declares `Capabilities.changes`, a `Changes` naming the kinds it takes, the efforts offered while the model in use is not known, the auto-compact sizes, and `compact_kept` when the program also keeps a size for that model past the session. Its session follows `ChangingSession`: `change(change)` makes one change, a model or an effort for this session only, in the program's own way that saves no default for its new sessions, and returns a `ChangeOutcome`. Where `compact_kept` is declared, the panel and the chat say that the program keeps an auto-compact size for that model on that computer and account, and never that it is for this session only. A command that saves a default is never used, even when it is the shortest way. A `Model` lists the efforts it takes, lowest first, as the program names them, so that the page offers only those.

The kernel (`kernel/session_changes.py`) gives a change only while the agent is idle, after the messages the person sent before it, and holds the session's message queue while it is made. A change asked while the agent works waits in memory, one per kind, and can be withdrawn until it is given (`kernel.sessions.changes`, `kernel.sessions.change`, `kernel.sessions.withdrawChange`, topic `kernel.sessions.changes.changed`). The harness answers `applied` only once the program's own record or screen confirms it, with the model and effort it confirmed; `busy` when the agent cannot take it yet (a draft in its message box, a question open), which keeps it waiting; `refused` when the program does not offer it; and `failed` when the outcome is unclear, with the reason in words safe to show. An applied model or effort becomes the session's in its record; a reply written before the change does not undo it, and the page shows the model and effort of each reply after it. Keys go to the terminal through `TerminalKeys`, which reads the screen with its colours and presses arrows, Enter and Escape.

A harness that also declares the kind `compaction` compacts the conversation now with the program's own command when asked (`kernel.sessions.change` with kind `compaction` and value `now`). It goes through the same queue: it waits while the agent works, can be withdrawn, and keeps its place among the person's messages. While the harness makes it, `kernel.sessions.changes` names it as `making`, with `since` when it began, so the page shows it under way with its time, and the call answers once it ended. The harness answers `applied` once the program's record says the compaction ended, with `ChangeOutcome.before` and `after`, the tokens before and after it, where the record names them; `refused` with the program's words when it would not compact; and `failed` when the program ended or did not finish in ten minutes. The chat says "Compacted on request · context 60% → 10% · took 42s", with the shares of the window where the session's record knows it and else the tokens ("120k → 20.5k tokens"), or why not; the page adds the time it ended after its first part. The sizes are the program's own count: in a short conversation Codex and Copilot can count more after a compaction than before it (on a two-line conversation, 20,360 to 24,212 and 22,103 to 22,262), and the page says what they wrote.

## How full the conversation is

A harness whose program records how full the conversation is gives its session `ContextSession`: `context()` returns a `Context` of the tokens the conversation held at its newest reply (or what a compaction left), the window the session runs with, and the point below it where the program compacts by itself, each None where the program's own record does not establish it; None for the whole while it has read nothing yet. The kernel reads it beside the usage (`kernel/usage.py`), on opening, on each change of state, every second while the agent works and again once a change was made, keeps it in the session's record and shows it as the session's `context` (`used`, `window`, `limit`, `at`) only when both the tokens and the window are known: a figure is never guessed. The record keeps the figures across a restart of the kernel until the harness reads new ones.

## What the agent does beside its answers

A harness whose program says when its agent compacts the conversation, or leaves work running in the background after its answer, gives its session `SideWorkSession` (`kernel/harness_side_work.py`): `side_work()` returns a `SideWork`, the newest compaction (`Compaction`: an id that reads the same when the session is opened again, its `trigger`, `auto` when the agent began it by itself and `manual` on request, when it began and ended, the tokens before and after it and how long it took, each None where the program's record does not say) and the commands and subagents running in the background (`Background`: the program's id of it, its `kind`, `command` or `subagent`, what it runs or is asked to do, and when it began), or None where it has read nothing. Only what the program's own record or screen establishes is reported: one whose end the program does not note is not shown, and a harness without the protocol shows nothing. The kernel (`kernel/side_work.py`) reads it every second while the session is open and shows it as the session's `work`, `compacting` (`trigger`, `since`) while one is under way and `background` (`id`, `kind`, `label`, `since`) while the agent's program runs, publishing the session's change only when it changes; the session's state stays the agent's own, so work in the background leaves it idle. A compaction that ended goes into the chat once, keyed by its id: "Compacted automatically · context 82% → 21% · took 14s", the tokens where the window is not known; one asked from the page has its notice from the change, and one that ended over a minute before the kernel began following the session, as before a restart, none. The contract suite (`testing/harness_side_work.py`) plays a compaction the agent begins by itself and a command and a subagent left in the background on each harness's stand-in, and checks that what a harness does not tell (the fixture `side_work_told`) it never reports.

- Claude Code: the `PreCompact` hook begins a compaction, with its trigger, and the transcript's `compact_boundary` ends it, with `compactMetadata` (trigger, `preTokens`, `postTokens`, `durationMs`); a stop, the next prompt or the program's end before the boundary forgets it. A Bash or Agent call with `run_in_background` starts work in the background, followed by the id its result names (`toolUseResult` `backgroundTaskId` or `agentId`, else the result's words), until a `<task-notification>` with its `<task-id>` or a `KillShell`/`TaskStop` call; what began before the program's last start is dropped.
- Codex: the rollout records a compaction only once it ended (`compacted`, with the count before it and the count that follows naming what it left), and the screen shows one under way (`Compacting context (12s • esc to interrupt)`); one in a turn the person's message began is the agent's own. Where Codex records the end of a command in the background is not established, so none is shown.
- GitHub Copilot: `session.compaction_start` (trigger `threshold` or the person's) and `session.compaction_complete` (`preCompactionTokens`, `postCompactionTokens`; a failed one is forgotten); a `bash` call in `async` mode, not detached, runs in the background until a `system.notification` of the kind `shell_completed` (matched by the shell's id, else the call's description) or `stop_bash`. A subagent's end in the background is not known to be logged, so none is shown.

## The commands and skills its agent takes

A harness that knows what its agent takes after a sign at the start of a word of its message box gives its session `CommandSession`: `commands()` returns `Command`s, the program's own commands first (`built_in`), then the skills its conversation lists, a plugin's with its `plugin`, each with the name typed after its `sign` (`/`, or `$` where the program takes skills after it), a description of one line or none, its `kind` (`command` or `skill`) and `menu` for one that opens a menu in the program's terminal rather than doing its work at once. It answers at once with what the harness read so far: what it must ask the program for, it asks in the background. The kernel gives them as `kernel.sessions.commands`, each name once per sign, the later one winning, and an empty list, `known` false, while the agent does not run, for a harness without it and for one that fails or takes more than five seconds; the page lists them when the person types the sign (`command-list.js`). The contract suite checks that they come at once, each name once per sign as one word, with a description of one line, the own commands first.

## One short question

A harness whose program can answer one question without a session declares `Capabilities.one_shot`, a `OneShot` (`kernel/one_shot.py`): the `command` that asks it, its `answer`, which reads what the command printed into a `OneShotAnswer` (the text, and the usage and the cost in dollars when the program gives them) or raises `ValueError` with a reason of one line, and a `time_limit`. The kernel (`kernel/harness_questions.py`) writes the instructions and the question into a private folder of the session's place, `instructions.txt` and `question.txt`, runs the command there once, under the session's own login, or in PRoot with its home, and removes the folder afterwards. The command asks the program's smallest model, with no tools, hooks, memory or project instructions, keeps no session and changes no setting, trust decision, history or default of the person's; a run that ends otherwise than 0 gives its last error line as the reason. A harness without it is never asked.

The kernel asks one question of this kind (`kernel/session_naming.py`): after the first exchange of a session it numbered at its start ("Claude Code 1"), while `kernel.sessions.autoName` is on and the session runs with its harness's own login, it asks for a name of at most three words in the conversation's language, given the folder, the names already taken and the first message and answer, each cut to 2000 characters. The record notes that the question was asked before it is, so a session is asked once, also across restarts and resumes; a failed, slow, empty or taken answer leaves the name, a longer one is cut at a word to 30 characters, and the session then shows `namedBy: "conversation"`. A name the person gave (`namedBy: "person"`), at the start or by renaming, is never replaced, also when the rename comes while the answer is awaited. Each call is logged in one warning line, the level the running server shows, with the session, the model, the tokens and the cost as the harness reported them; it is not added to the session's usage (`kernel.usage.*`), which counts the conversation's replies from the harness's own records, and the page shows none of it.

Only a session on its harness's own login is named. A model source's secrets, such as an API key or a gateway token, reach only the harness's launch, through the place's private launch environment, and are never kept with the record; the one-off run is a plain command in the place, which carries no secrets, and putting them on its command line or into files of its folder would expose them. A session on another model source therefore keeps its numbered name.

## Copying a conversation for a side chat or a fork

A harness whose program can continue a copy of a conversation offers a side chat (`kernel.sideChats.*`, `kernel/side_chats.py`) and a fork (`kernel.sessions.fork`, `kernel/forks.py`) by following `CopyingHarness` (`kernel/harness_copies.py`, exported by `qoqpit.plugin_api`): `copy(request, ConversationCopy(conversation, note), place)` gives a `CopyLaunch`. Without `request.resume` its launch starts a new conversation that begins as a copy of `conversation` as it stands, and leaves the original as it was; with `request.resume`, the copy made before, it resumes that copy, never the original, so two agents never run one conversation. The launch carries the copy's own `conversation` when it is known, else the harness finds it as for a new session. `note` tells the agent it is a side chat beside the session, or a fork that keeps the original's role and knowledge but none of its duties, and must not carry on its work: a harness that carries its instructions on every launch adds it to them and answers `told=True`; otherwise the kernel gives it as the first message of the copy. The kernel launches both kinds of copy alike (`kernel/copies.py`), except that a fork is a copy only at its first launch: its later launches, and a switch of its agent to another harness, launch it as any session. A copy starts in `request.folder`, which for a fork may be a new Git worktree; a harness whose program finds a conversation only by its folder follows `FolderBound` with `copies_in_original_folder = True` and offers no fork into another folder. A side chat or fork that fails after its copy was made has the harness remove the copy from its own store where it follows `DiscardingHarness`: `discard_copy(NativeConversation(session, conversation, folder, proot_home), place)`, a no-op where the copy is not there, never naming the original; a `NativeFileHistory` harness does it through its layout, the conversation's files and `NativeFileLayout.copy_folders`, the folders that hold only it (`remove` of `remote/native_files.py`). A harness without `copy` offers no side chat and no fork. The contract tests are `HarnessCopiesContract` (`qoqpit.testing.harness_copies`), part of `HarnessContract`, skipped for a harness that makes no copies; `CopyingFakeHarness` (`qoqpit.testing.fake_copying`) is the fake for code built on them.

Claude Code resumes the original with `--fork-session` and the new `--session-id`, and its note goes into `--append-system-prompt` on every launch of the copy, with `--system-prompt-snapshot off`, without which a resumed conversation keeps its recorded system prompt and drops the one appended. Claude Code resumes only a conversation of the folder it runs in, so it is `FolderBound`: its fork goes on in the original's folder. Codex runs `codex fork` with the session's options and the original's id, and the kernel tells the copy its note in its first message. Copilot's launch wrapper copies the original's folder under `session-state/` to the new id (without the files that mark the process holding it), puts the new id into its log's first line and `workspace.yaml`, and Copilot resumes that; its note is in the agent profile's instructions on every launch of the copy. A failed copy goes as Claude Code's transcript, Codex's rollout, and Copilot's whole `session-state/<id>` folder, with a `.<id>.copying` folder the wrapper was making.

## A real program: Claude Code

The built-in `claude-code` plugin is the harness of Claude Code. What it does, and what Claude Code taught, as seen on version 2.1.337:

- **The conversation is fixed at launch.** A new session runs `claude --session-id <id>`, the id derived from the session's own, so a launch made again names the same conversation; a resume runs `claude --resume <id>`, which keeps the id. Claude Code writes the transcript to `<configuration>/projects/<folder, each character but letters and digits made "-">/<id>.jsonl`, `~/.claude` unless `CLAUDE_CONFIG_DIR` says otherwise. The plugin takes the path from the hooks rather than building it, and it follows a new transcript when `/clear` begins another conversation. A session opened again after the kernel restarts reads its launch's whole `state.jsonl`, as its program may still run; a launch made again, to resume a session whose program ended, keeps of the earlier one only the transcript it followed and when it last heard from it, so the conversation and usage read the same and the state is that of the new program.
- **A message from another agent reaches an idle agent through a channel.** The input box takes a message only when it is empty, so a draft left in it holds every message behind it. With a first-party login (`claude auth status` says `firstParty` and is signed in, or the launch carries `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`, as a session in a container does, and no `CLAUDE_CODE_USE_*` cloud variable) a launch also gives Claude Code `--mcp-config` with the launch folder's `mcp.json` and `--dangerously-load-development-channels server:qoqpit`; the MCP server it names (`channel_server.py`, standard library only) pushes each line the kernel appends to the folder's `inbox.jsonl` as a channel message, and writes `channel-ready` once Claude Code has initialised it. Claude Code asks at every start whether to load development channels; the plugin answers it as it does bypass permissions (`channel.py`: the whole question, read twice alike, at most 8 keys, none once anybody has typed). Only a message from another session's agent, to an agent whose state is idle, goes this way (`WaitingInput.from_agent`); the person's own messages, and any message to a working agent, are typed in the box. The message must name a `sender` in the channel's `meta`: with none, Claude Code's agent declines it as a message from outside. The transcript records it as `<channel source="qoqpit" sender="…">`, the text between a line break each way, in a `queue-operation` and a `user` entry whose `origin` is `{"kind": "channel", "server": "qoqpit"}`, which `text.py` reads as the person's message with the tag removed. A message the transcript does not show within 15 seconds is typed in the box, and after two such messages the session leaves the channel alone.
- **Hooks for one launch, and the person's settings untouched.** `--settings <file>` adds the launch's hooks to the person's own: lists such as hooks are merged, and no file of the person's is written. The hook is a small script in the launch's folder (`python3` in the place); it appends a line per event to `state.jsonl` there and prints nothing, since Claude Code gives the agent what some hooks print.
- **What each event means.** `UserPromptSubmit` and `PreToolUse` are working; `PermissionRequest` is waiting for a permission, and `AskUserQuestion`'s `PreToolUse` waiting for an answer; `Stop` is idle, or waiting for the person when its last words end with a question; `StopFailure` is idle; `SessionEnd` is the end, but for the reasons `clear` and `resume`, after which the program goes on. `PreCompact` begins a compaction, its `trigger` `auto` or `manual`, which the hook's line keeps beside the source of `SessionStart`. `UserPromptSubmit` comes when a message is typed, even while the agent works and queues it; messages queued until the end of a turn are then taken with no hook at all, so a new person's entry in the transcript, later than the last hook, means working again. Esc runs no hook; the transcript records `[Request interrupted by user]`. For a turn that ends in some other way without a hook, Claude Code's own status, `<configuration>/sessions/<pid>.json`, says `idle`.
- **The transcript.** One `user` entry per message the agent takes, its content a string, also for each of several messages queued at once, two equal ones included. A message typed during a tool call is instead an `attachment` of type `queued_command`. An `enqueue` can confirm that a typed message entered the native queue when its text and transcript position match the kernel’s saved attempt. A `dequeue` names no message. The matching `user` or `queued_command` entry settles which message was taken. A reply is several `assistant` entries with one `message.id`, a block each, each with the reply's usage so far. The counter keeps the highest figures seen for the message id. Replies of the model `<synthetic>` used no tokens; `isSidechain` entries are a side task's, `isMeta` and `<command-name>` entries are not the person's words. A long paste is stored inside `<pasted_content id="…">` tags, and the person's own text that looks like the tag is escaped (`<\pasted_content`); a short paste of several lines is stored as typed. Nothing in an entry tells a message the plugin typed from one the person typed in the terminal: only order and time do.
- **Effort.** Each `assistant` entry names the reasoning effort its request ran with, `effort` beside `message` (`low`, `medium`, `high`, `xhigh`, `max`), so a change made with `/effort` or `/model` shows from the next reply. The plugin gives it with that reply's usage.
- **Subagent usage.** The plugin reads each conversation’s `subagents/*.jsonl` beside its transcript, under the folder named for the conversation id. It takes only the reply id, model, time and counts, combining any repeated reply ids with those in the main transcript. `cache_creation.ephemeral_1h_input_tokens` gives the part of the cache writes priced at the one-hour rate. A model without that rate uses its regular cache-write price.
- **Questions in the terminal are answered only for folder trust on a consented Start, and for bypass permissions (see above).** In a folder Claude Code has not been told to trust, it asks whether to trust it before any hook runs and before any transcript or status file exists, so the plugin reads that question off the screen, from its footer (`Enter to confirm`, `Esc to cancel`), and reports it as waiting for a permission. When the person's Start carries consent to trust the folder, the plugin chooses `Yes, I trust this folder` once, with Down and Enter, since `No, exit` is preselected, only when the whole question names the session's own folder and nobody has typed in the terminal. In a folder below a Git repository's root the question adds `This folder is part of the repository at:` with the root and offers `Yes, I trust this folder and its repository`; in a folder with `.claude/settings.json` it adds `Trusting this folder loads .claude/settings.json.` before `Security guide`, also together with the paragraph. A linked worktree, or a folder in one, is asked about as part of the main repository, whose root the paragraph names. These are answered when the named root is the verified one, found from the files alone: the first `.git` above the folder, and for a `.git` file its `gitdir:` folder under the main repository's `.git/worktrees` and that folder's `commondir`. Claude Code then keeps `hasTrustDialogAccepted` for the repository's root, or the folder, in `~/.claude.json`, and asks nothing in the repository's other worktrees. The home folder, Claude Code's own folder and `/`, as the folder or the repository's root, a folder whose situation cannot be verified (`GIT_*` overrides, another working folder, a `.git` file of another kind, such as a submodule's) and every other variant of the question are left to the person, with the reason. Other start-up questions, such as a changed default, are waiting for an answer. A key typed into such a question answers it, so a message given meanwhile is held, and typed once the question is gone. `--add-dir <folder>` asks the same trust question at every launch, so a kind's reference material is named in the instructions (`--append-system-prompt`) and made readable with a permission rule of the launch's settings, `Read(//<folder>/**)`, without a question; the instructions given at the start are kept with the conversation and reach a resumed session too.
- **Questions answered from the chat.** While a `PermissionRequest`, or `AskUserQuestion`'s `PreToolUse`, says the agent waits, the plugin reads the question off the whole screen (`plugins/claude-code/questions.py`): below the last full-width rule its title, for a permission the command between two dashed rules, the numbered rows with the cursor `❯` on one, and `Esc to cancel` at the foot. A number picks its row at once; `Type something` takes the person's words, reached with the arrows and sent with Enter. With the cursor on it the hint says `Enter to submit`, and the words typed take the row's place, wrapped under it with a deeper indent; the reader reads them back from that row, and sends Enter only when they are the words typed (recorded with Claude Code 2.1.339 against a local stand-in of its API, at 80 and 150 columns). The question tool's form of several questions or several choices (`☐`), a third dashed rule, rows out of order or no cursor are not recognised, and stay in the terminal. The question goes as soon as a hook says the agent works or is idle again.
- **Not signed in.** Claude Code asks at its start how to sign in (`Select login method`), and gives a message it cannot send while its login is missing or no longer valid an error of its own in the transcript (an `assistant` entry with `isApiErrorMessage`, `Not logged in · Please run /login`), the message itself taken before it. Either is reported as waiting for a login (`login`) with where to sign in as the reason (`Sign in on <place>: run /login in Claude Code's terminal`), the second until a later entry of the main conversation, such as the record of `/login` or a reply. Messages given meanwhile wait in the kernel's queue, and are typed once it ends.
- **Its own models.** The models are the rows of Claude Code's `/model` picker. Opening the picker in a terminal would leave a trust decision, a transcript and history behind, so the plugin asks Claude Code's print mode instead: `claude -p --input-format stream-json --output-format stream-json --verbose --no-session-persistence --settings '{"disableAllHooks": true}'`, given one `initialize` control request (`plugins/claude-code/model_reader.py`). Its answer lists the same rows, in the same order, with the same labels, and Claude Code calls no model for it, asks no trust question in print mode and keeps no session; it takes about half a second. A row's id is the model its description names, as in "Custom Opus model (claude-opus-5-5[1m])", or else the row's `value`, never one built from its label; a row named by family ("Opus", described "Opus 5.5 · …") takes the name its description gives, and the "Default" row is the page's default model (`models.py`). An account in PRoot, with a home of its own, lists rows named by family where the person's settings name custom models.
- **A model source.** Without one, Claude Code runs with its own login, and a model chosen from its own is `--model <id>`. With one, the source's options come before the plugin's arguments, the model is `--model <id>`, and the source's environment and secrets are the launch's environment. The endpoint source reaches a gateway when its variables are the ones Claude Code reads: `ANTHROPIC_BASE_URL` for the address, and `ANTHROPIC_AUTH_TOKEN`, or `ANTHROPIC_API_KEY` for a gateway that reads the `x-api-key` header, for the key.
- **One short question.** `claude -p --model haiku --tools "" --strict-mcp-config --disable-slash-commands --no-session-persistence --settings '{"disableAllHooks": true, "autoMemoryEnabled": false, "claudeMdExcludes": [...]}' --output-format json --max-budget-usd 0.05 --system-prompt <instructions>`, the question on its input, ended after 45 seconds (`one_shot.py`, `one_shot_asker.py`). `--bare` would be the shortest way, but it reads no OAuth login, so it is not used. The JSON result gives the text, the model in `modelUsage`, the usage and the cost (`total_cost_usd`); `is_error` or a `subtype` other than `success` is a refusal. Two real trials compared the account's files by content before and after: the call wrote no transcript, history entry, project entry in `~/.claude.json`, trust decision, setting or default. Claude Code may keep its own small usage-reporting note under `~/.claude/plugins/store/` (`cc-plugin-agents-md_builtin-<hash>.json`, naming the process's session as one whose AGENTS.md usage rows were queued); both trials found one such file of 92 bytes holding one entry for a session that was not the conversation's, written as the call ran, with the same name and size each time: it holds one entry, replaced rather than added to. A trial on version 2.1.339 named a session with `claude-haiku-5-5`: 886 fresh input and 192 output tokens, $0.000185 as Claude Code reported it.
- **Typing.** A message of one line is typed, then Enter; one of several lines is a bracketed paste, then Enter, since a newline typed alone would send it in parts. Before Enter the plugin reads the message box back. Claude Code (as seen on 2.1.339) draws each line of the text as rows of its own: it breaks a long line at a space, which it leaves out (or pads with spaces), and inside a word longer than the row, so a message whose header wraps over several rows is recognised row by row; a paste of more than three lines or more than 800 characters shows as `[Pasted text #N +M lines]`, M being the number of line breaks. Rows hold the width less four columns, and the box shows at most `max(3, (height - 10) // 2)` of them: a taller draft scrolls to its last rows under a top border `─── ↑ N more ───`, N being the rows out of view. The plugin then sends the draft only when the rows shown are exactly the last rows of the message drawn at that width and N is the number of the others; the message id in its header makes this safe after a restart too. Unlike Codex and Copilot, it keeps the cursor on a row that fills the box (checked at 150 columns). Claude Code runs its `SessionStart` hooks and its status line before it draws the message box, so the first message waits, after the settle time and within the start time, until the box or a question is on the screen.
- **Changes.** `/model` or `/effort` typed with a value saves it as the default of every new session, so the model and the effort are chosen in the `/model` picker, as the Ona cockpit does (`choices.py`): the arrow walks to the model's row, or for an effort ←/→ move the slider under the rows from its left end, and `s` keeps the choice for this session only; Enter, which sets a default, is pressed only to answer "Switch model?". A picker without `s` leaves the session as it was. While the plugin drives the picker, from typing `/model` until the picker is closed, its look at the screen takes the picker for no question, so the session stays idle; a question that shows once it is closed is one. The auto-compact window is `/autocompact <size>`, which Claude Code (2.1.339) also writes into `~/.claude/settings.json` as `modelSettings.<model id>.autoCompactWindow` in tokens, so that its later sessions of that model on that computer and account take it too. Claude Code says what it did in the transcript, as ``<local-command-stdout>Set model to `Sonnet 5.5` for this session only with `high` effort</local-command-stdout>`` or "Auto-compact window for … set to 400k tokens", the only confirmation taken; "saved as your default" is a failure. A row's efforts are its `supportedEffortLevels`. A compaction is `/compact`: its end is the `system` entry `compact_boundary` it writes, whose `compactMetadata` names `preTokens` and `postTokens`; an error it writes (`<local-command-stderr>`) is a refusal, and before the first message there is no transcript and nothing to compact.
- **Context** (`context.py`, as the Ona cockpit's `claude_context`). The tokens are the newest main reply's input (fresh, cache writes and cache reads), or the `postTokens` of a newer `compact_boundary`. The window is the auto-compact window Claude Code was given: `CLAUDE_CODE_AUTO_COMPACT_WINDOW` in its environment, else `--autocompact`, else the first settings scope that names one (managed, `--settings`, local, project, user), the model's `modelSettings` entry before `autoCompactWindow` for every model, capped at 200k under `CLAUDE_CODE_DISABLE_1M_CONTEXT`. They are read from `/proc` of the terminal's process and its settings files, at most every 15 seconds and again after `/autocompact`. Claude Code compacts by itself 33k below the window. On `auto`, its default, Anthropic picks the window per model and session (on 2.1.339, 400k for a new session of a 1M model and 1M for a resumed one) and Claude Code writes it nowhere outside its screens. Such a session shows instead the share Claude Code gives its status line, with the tokens it is of: from 2.1.336 on, `used_percentage` is a share of the window it compacts by itself in, and the ring is coloured near and full by it; before 2.1.336 it is a share of the model's whole context window, said so and never coloured as close to compacting. The version is the status line's own `version`. No window is ever worked out from the share. Claude Code gives none before the first reply nor after `/compact` until the next one, so the ring is not shown then, while a session with a known window keeps the size the compaction left. With `DISABLE_COMPACT` or `DISABLE_AUTO_COMPACT` there is no ring.
- **Status line for one launch** (`status.py`). The launch's `--settings` names a status line command, in the same one value as the hooks; it overrides the person's own for that session only, and a managed one would override it. Claude Code runs it at the start, after each reply and after `/compact`, in a trusted folder only. It keeps `context_window`'s `total_input_tokens`, `context_window_size` and `used_percentage` and the `version` in `status.json` in the launch's folder, then runs the person's own status line command, the first one their local, project or user settings name, with the same input, and prints its output unchanged, so their line looks as before; without one it prints nothing. Claude Code keeps one row for a configured status line, so a session without the person's own line shows one empty row under the input box. It always ends with 0, after at most 10 seconds of the person's command, whether or not Qoqpit is running. The person's `padding` and `refreshInterval` are not carried over.
- **Panels** (`api.CommandPanels`, in `kernel/command_panels.py`, shared with Codex). A command such as `/usage` or `/help` shows a panel in the terminal and writes nothing in the transcript while it shows, and `/usage` nothing when it closes. For 30 seconds after a command is typed, the plugin looks at the screen. If a question shows, or the input box goes (a panel taller than the terminal hides its `esc to close`), and Claude Code wrote nothing in its conversation meanwhile, the command is taken as a command result saying that Claude Code shows it in its terminal. The panel then counts as a question until the box is back, so the next message waits for it. While a session waits for something its terminal answers and the chat shows alone, the chat's line offers Open the terminal, which shows the terminal beside the chat, or alone in a narrow window.
- **Commands** (`commands.py`). Claude Code's own commands, which no transcript lists, are the Ona cockpit's list, those that open a picker or a panel marked as a menu. The skills and commands it lists for the session come in the transcript as an `attachment` entry of type `skill_listing`: one line `- <name>: <what it is for>` each, a plugin's as `<plugin>:<name>`, or the name alone, listed in `names`, when the descriptions do not all fit; it writes another when plugins add to it, and a side task's is left out. They are read as the transcript is followed, and a listed name wins over an own command of the same name. The shape is the one the Ona cockpit reads; the hand-made transcript of the tests holds none.

The plugin's tests play its contract driver as Claude Code writes its hooks' events and its transcript, read a transcript made by hand in Claude Code's shapes (`tests/fixtures/claude-code/`, with the usage counted by hand), and run a stand-in for Claude Code on the local place (`tests/claude_stand_in.py`).

## A real program: Codex

The built-in `codex` plugin is the harness of Codex, as seen on version 0.174.0. It runs `codex` in a terminal and reads three things: the session file Codex writes, its screen, and `codex debug models`. It installs no hooks.

- **Updates.** Before a launch, the plugin asks the place where `codex` on the `PATH` comes from. Codex that npm installed globally is compared with the newest release `npm view @openai/codex version` gives; an older one is updated with `npm install -g @openai/codex@<newest>`, as Codex's own `Update now` would, and the session's chat says that the update runs and how it ended (`LaunchRequest.tell`). That Codex then starts with `-c check_for_update_on_startup=false`, so it never stops at its own update question. A failed update is said in the chat, and the Codex there starts as it is. A place found up to date is not asked again for 30 minutes. Codex installed otherwise starts as it is, with its own check on.
- **Panels.** `/usage` opens a menu in place of the input box and writes nothing in the rollout. As for Claude Code, `api.CommandPanels` takes a command typed when, within 30 seconds and before the rollout grows, a question shows or the box goes: it becomes a command result saying that Codex shows it in its terminal, and the menu holds the next message until the box is back. A command typed before the rollout is known is not watched.
- **Conversation ownership.** A session runs `codex --no-daemon` as the terminal's pane process. The finder looks only at regular rollout files that process holds open for writing. The first record must identify a Codex TUI session and its ID must agree with the filename. Codex opens the rollout when it takes the first message. After `/new` and the next message, it can hold both rollouts open and still update the old one. The finder chooses by the conversation's creation time in its metadata. When two candidates have the same creation time, it waits. A Qoqpit resume names the last observed conversation explicitly with `codex resume <id>`.
- **A server of its own.** A new session (not a resume, no model source) whose `codex` has `--remote` and `codex app-server --listen unix://` starts a Codex app server for itself: the pane runs `sh -c`, which has `appserver_helper.py` (stdlib only, written to the launch folder) start `codex app-server --listen unix://<launch folder>/app.sock` with the launch's `developer_instructions` (the terminal ignores that option against a server), waits for it, and `exec`s `codex --remote unix://<launch folder>/app.sock`; the shell starts it so that it has the launch's environment. A watcher ends the server with the terminal or when the launch folder goes. If the server does not start, the shell runs `codex --no-daemon` as before. Resumed sessions stay as before, since a remote resume keeps its stored permissions and takes none. The conversation is then found by the server's rollout (`server.pid`), whose first record has the source `vscode`. A message from another agent for an idle Codex whose rollout is open is given as a `turn/start` by the helper over a second connection (`initialize`, `thread/resume`, `turn/start`), through the same paste confirmation as a typed one, so a draft in the terminal's box is left alone; if no record shows within 15 s it is typed as before, and after two failures the server is no longer used. A message for a working agent, and the person's own, are typed. Checked with Codex 0.177.3 and 0.178.0 (Mac): the draft stayed in the box while the message was taken, `turn/steer` can join a running turn.
- **Supported places.** The place must run Python 3 on Linux with readable `/proc` process and descriptor information, or on macOS, where the finder reads the same through libproc (`proc_pidinfo`, `proc_pidfdinfo`, `proc_listpids`) and the environment from the kernel's argument area (`KERN_PROCARGS2`). The plugin checks this before starting the terminal. The supported launch has the native Codex process as the pane PID; installs that leave a shell or another launcher as the pane process are outside that boundary, except on macOS npm's `node` launcher whose only child is the native Codex of the same user, which the finder follows to that child. The session directory and SQLite index identify saved conversations but have no pane binding. [Codex hooks](https://learn.chatgpt.com/docs/hooks) can report the transcript path after the person trusts them. [Codex app-server](https://developers.openai.com/blog/codex-as-a-platform) can identify threads for clients it serves. Qoqpit's standalone terminal uses file descriptors to discover the conversation without adding hooks or changing the launch architecture.
- **What the file says.** `event_msg` lines carry the turn: `task_started` is working, `task_complete` is idle, or waiting for the person when its `last_agent_message` ends with a question or it has an `error`, and `turn_aborted` (Esc) is idle. `item_completed` carries the person's message (`UserMessage`) and the agent's words (`AgentMessage`), and a `CommandExecution` whose `status` is `failed` makes its result an error. Tool calls and their results are `response_item` lines (`function_call`, `custom_tool_call`, `local_shell_call` and their outputs), with the call's `call_id`. The `response_item` messages repeat the conversation in the model's own form and are not read. A message typed while the agent works joins the current turn as an `UserMessage` of its own, so it is `queued` and taken in that turn.
- **Usage.** One `token_usage_record` per reply, keyed by its `response_id`, with the reply's `model` and `usage`. Codex's `input_tokens` include the cache reads (`cached_input_tokens`) and the cache writes (`cache_write_input_tokens`), so the fresh input is what is left of it, and the output is `output_tokens`. The `token_count` events repeat earlier counts and are not counted. Each record names its turn (`turn_id`), and each turn's `turn_context` names the reasoning `effort` it runs with, `null` for a model without one; a reply's effort is that of its turn, so a choice in the model picker shows from the first reply after it. `thread_settings_applied`, written when the picker applies a choice, is read only to confirm the picker's outcome. The agent's words and tool calls of a reply are given once its record names the reply. Codex also asks the model for a title of each new conversation, a request of its own that no file records, so its tokens are not counted.
- **Questions in the terminal are answered only for folder trust and the hooks review on a consented Start.** Codex asks whether to trust a Git folder, to sign in, to approve a command or to review hooks on the screen. While it loads it first draws an empty message box under its banner (`>_ OpenAI Codex (v…)` and `? for shortcuts` alone), which is not yet a composer, since a question may follow it. When the person's Start carries consent to trust the folder, the plugin answers Codex's folder question once, with Enter on its preselected `1. Trust and continue`, and only when the whole question names the session's own folder and nobody has typed in the terminal. In a subfolder of a Git repository, and in a linked worktree or a folder in one, the question adds `Note: You’re in a subdirectory of a Git project. Trusting will apply to the repository root:` with the root, the main repository's for a worktree, and is answered when that root is the verified one, found as for Claude Code; a project `.codex` folder changes nothing on the screen. Codex then keeps `trust_level = "trusted"` for the repository's root in its `config.toml`. The home folder, Codex's own folder and `/`, as the folder or the repository's root, and a folder whose situation cannot be verified (`GIT_*` overrides, another working folder, a `.git` file of another kind, such as a submodule's) are left to the person, with the reason. Codex asks nothing for a folder outside any Git repository, such as a new folder Start creates, which therefore starts without a question. Codex then reviews the hooks that are new or changed (`Hooks need review`, `2 hooks are new or changed.`). On a consented Start the plugin chooses `2. Trust all and continue` once, with Down and Enter, since that choice takes Enter to confirm, only on the whole known review with `1. Review hooks` or that choice selected, under the same conditions as the folder question, and when nobody has typed in the terminal; Codex then keeps each hook's `trusted_hash` under `[hooks.state]` in its `config.toml` and asks again only when a hook is new or changed. Without consent, or on another screen, the session waits for permission with `Review hooks in the Codex terminal.`. Every other question, or another variant of these, is left to the person. The plugin reads the screen at startup, while a question shows, and while the agent works and its file has been quiet for a while. A question is known by its footer (`Press enter to confirm or esc to cancel`, `enter continue · esc back`, `Press enter to continue`). It waits for permission when the question speaks of trust, approval or allowing, and for an answer otherwise. The kernel keeps a message waiting until the plugin can read the current composer. Codex checks the composer again before pressing Enter.
- **Not signed in.** Without a login Codex asks at its start to sign in (`Sign in with ChatGPT`, `Press enter to continue`). The plugin reports it as waiting for a login (`login`), with where to sign in as the reason (`Sign in on <place>: choose Sign in with ChatGPT in Codex's terminal`), and holds the messages given meanwhile in the kernel's queue until Codex draws its message box.
- **Questions answered from the chat.** A question of the question tool (`request_user_input`) is the agent's own words in the rollout, its title and choices (`plugins/codex/questions.py`). Codex keeps it aside under `Queued follow-up inputs` (`? 1 question`, `shift+← to answer`) until the person brings it forward. To answer, the plugin brings it forward with shift+←, checks again that the form shows the same title, the same choices with `Other` for the person's words and `enter submit … shift+→ main prompt`, and goes back with shift+→, typing nothing else, when it shows another. The words typed take the row of `Other`, wrapped under it, and are read back from it before Enter (recorded with Codex 0.174.0 against a local stand-in). After a while Codex adds how long a question kept aside waits (`? 1 question · 19s`). A command approval is the numbered list that ends the screen under a head that asks to allow or approve, with a line of `enter` and `esc` hints below; its rows are reached with the arrows, then Enter. A screen of another shape has no question.
- **A model the account does not offer** ends the turn at once with `task_complete` and an `error` (`model_not_found`): the plugin gives the error's message as the agent's words and reports waiting for an answer.
- **No hooks.** The plugin installs no hooks of its own. Codex runs a hook only once it is trusted, which it asks on the screen (`Hooks need review`) and keeps in the person's `config.toml`. The file and the screen together are enough.
- **Instructions.** A kind's instructions, with the folder of its reference material named in them when it exists, are `-c developer_instructions=<TOML string>`, which adds them to Codex's own for this launch only. Codex keeps them with the conversation, so a resume is launched without them. Codex's sandbox lets the agent read outside its working folder, so the reference material needs no option of its own.
- **Models.** The plugin's models are those `codex debug models` lists with the `visibility` `list`, read once by the plugin's background job while the kernel serves (`qoqpit schema` does not run it; a stop kills a read in progress); until then, and when Codex cannot be run, it offers none. Without a model source, a model named for the launch must be one of them, `--model <id>`. With one, the source's options come right after `codex` (and `resume`), and its environment and secrets are the launch's environment. The endpoint source as it is does not reach Codex: with only `OPENAI_BASE_URL` and `OPENAI_API_KEY` set, Codex still asks the person to sign in; a source for Codex names a model provider through options (`-c model_provider=...`, `-c model_providers.<name>.base_url=...`).
- **One short question** (`one_shot.py`, `one_shot_asker.py`). `codex exec --json --ephemeral --skip-git-repo-check --ignore-user-config --ignore-rules --sandbox read-only -c approval_policy="never" -c features.shell_tool=false -c features.hooks=false -c web_search="disabled" -c project_doc_max_bytes=0 -c developer_instructions=<instructions> --model <id> -c model_reasoning_effort=<lowest> -`, the question on its input, ended after 45 seconds. Codex's catalog names no size or price, so the model is the first listed whose id has a word of a small model (`mini`, `nano`, `luna`, `lite`, `flash`, `small`), else the first listed, else Codex's own. The answer is the last `agent_message` of the JSON events and its tokens those of `turn.completed`, its input less the cached part being fresh; `turn.failed` or an `error` is the reason. Codex reports no cost.
- **Changes.** The model and the reasoning level are chosen in Codex's `/model` picker ("Select Model and Effort", then "Select Reasoning Level for …", with Max and Ultra behind "More reasoning…"), whose rows wrap under Up and Down and where Esc goes back a step. On a level Enter saves it as the default in `config.toml` and `s` keeps it for this session only, so only `s` is pressed; a picker that offers no `s` leaves the session as it was. A new model goes on at the level the session had where it takes it, else at its own default. Codex confirms with "Model changed to <model> <level> for this session only" on its screen and `thread_settings_applied` in its file. A model's levels are its `supported_reasoning_levels`. A compaction is `/compact`, typed as a message: Codex writes a `compacted` record, then a `token_count` with no request whose `total_tokens` is what the compaction left; an `error` event meanwhile is a refusal.
- **Context** (`rollout.py`, as the Ona cockpit reads it). Each `token_count` event names the last request's `input_tokens` and the window, `model_context_window`; the count after a compaction has only its `total_tokens`. Codex compacts by itself at nine tenths of the window, or at a lower `model_auto_compact_token_limit` it was started with.
- **Typing.** Every message is a bracketed paste, a short pause, then Enter: an Enter typed right after the text is lost. A paste of more than 1000 characters shows as `[Pasted Content N chars]`, N counting characters after line endings become LF, the header of an agent's message included. A shorter one is drawn in rows of the width less three columns: Codex breaks a line at spaces, which it leaves out, also after a row that fills the width, and inside a hyphenated word after a hyphen (`480f576e-` / `d3c2-…`); it balances the rows of a line, so a row may end before a word that would still fit (seen at 40 columns: `session "Claude` / `B" (session`), but never on a line whose rest fits in the row. After a last row that fills the width, the cursor takes an empty row, which the plugin reads as the end of that row. Esc stops a turn, and `/exit` ends Codex. The plugin writes nothing of the person's: the model and the instructions are options of the launch, and the saved defaults in `config.toml` stay as they are. Codex itself adds flags of its own screen to `config.toml` the first time it starts in a home (`[tui] screen_reader_detection_done`, and `[tui.model_availability_nux]` once it shows its box), whoever starts it, and a `-c` option does not stop it.
- **Commands** (`commands.py`). Codex's own commands are the Ona cockpit's list of what its list after a slash shows (0.169.0), those that open a picker marked as a menu. Its skills are taken after `$`, as the rollout tells the model of them: Codex 0.169.0 in a message holding `<skills_instructions>`, under `### Available skills`, one line `- <name>: <what it is for> (file: <path>)` each, as the Ona cockpit reads it; 0.174.0 also keeps the host's skills in its `world_state` entry (`state.host_skills.body`), read the same way. The newest list read wins. The recorded session file shortens both, so its own commands are all it gives.

The plugin's tests play its contract driver as Codex writes its session file and draws its screen, read a session file Codex itself wrote against a stand-in model (`tests/fixtures/codex/`, with the usage counted by hand), and run a stand-in for Codex on the local place (`tests/codex_stand_in.py`), with a home of the test's own. Every test kernel finds the stand-in first on its `PATH` (`tests/conftest.py`), so none reaches the person's Codex.

### GitHub Copilot

The built-in Copilot plugin follows the interactive Copilot CLI. It was checked with
version 1.0.121 on Linux.

- **Launch and resume.** A new terminal gets a UUID through `--session-id`. A resume passes
  the same UUID to `--resume`. A launcher records the path to that session's
  `events.jsonl` using the terminal's own `COPILOT_HOME`, or its default. This also gives
  a reopened kernel the same log. The launcher removes `GH_TOKEN` from the Copilot process
  because the native CLI rejects classic GitHub tokens. The person's other authentication
  sources, native model and permission defaults, and other harnesses' environments stay in force.
- **Instructions.** A kind's saved instructions become a private Copilot agent profile,
  selected by `--agent` in the session's own `--add-dir`. The plugin supplies the same
  version on resume. The profile also tells the agent where the kind's reference files are.
  The working tree and the person's Copilot settings need no changes.
- **State and conversation.** The log provides stable event IDs, replies, tool activity and
  permissions. The terminal snapshot detects native startup dialogs and guards input.
  The kernel keeps messages waiting until the composer is ready. The plugin verifies the pasted draft
  before submitting it. Copilot (as seen on 1.0.122) draws each line of a draft as rows of
  its own, five columns narrower than the terminal, broken at a space it leaves out or
  inside a long word; after a last row that fills them, its cursor takes an empty row of its
  own, which the plugin does not count as part of the draft. Over what a longer, earlier
  draft left on a row it writes spaces, which the joined screen keeps: the plugin allows
  them at the end of the rows before the last, and on the last ignores those past the
  cursor, which Copilot leaves right after the text, so a space the text ends with still
  counts. It shows a paste of more
  than ten lines as `[Paste #N - M lines]`, M being its number of lines; the plugin
  recognises both. Its box shows at most `max(3, (height - 4) // 2)` rows (as its 1.0.118
  package sets them) and then only its last rows, with no sign that others are hidden (the
  first row shown takes the prompt). A message of ten lines or fewer and taller than that is
  sent when the box is at that full height and its rows are exactly the end of the message
  drawn at that width, with some of the text left above them: the box was empty before the
  paste, and a box that is not full, or shows another end, leaves the message uncertain, its
  row quoting what the box shows. A change in the rows out of view cannot be seen. If the box
  shows another count or an edited draft, the plugin leaves it in the terminal. Review it there and press Enter to send it, or use
  Ctrl+C in the composer to clear it. Remove a row with uncertain receipt before sending
  the next message through the API. The plugin never submits an unconfirmed draft again.
  Use the terminal for native slash and shell commands. Conversation
  switches made inside the native CLI, such as `/new` or `/fork`, are outside the plugin's
  session lifecycle. Start another Qoqpit session to keep its chat bound to its own conversation.
- **Folder trust on a consented Start.** In a folder its `config.json` does not list in
  `trustedFolders`, Copilot (as seen on 1.0.122) asks `Confirm folder trust` in a box over the
  terminal's whole width, with the folder, its paragraphs and `1. Yes`, `2. Yes, and remember
  this folder for future sessions` and `3. No (Esc)`, wrapped to the width. It asks the same in
  every folder, inside a Git repository or not. While the box is taller than the terminal it
  shows only its rows up to the selected choice and says `pgup/pgdn to scroll`: in 80 columns
  and 24 rows it leaves out `3. No (Esc)`, in narrower terminals the folder too. When the
  person's Start carries consent to trust the folder (`workspaceTrustOnStart`), the plugin
  presses Enter on the preselected `1. Yes` once, only when the whole question names the
  session's own folder, verified from the terminal's process, with every paragraph and
  `1. Yes` shown, and nobody has typed in the terminal. As it starts, Copilot asks the
  terminal about its modes and colours; the page's terminal view answers through the API, and
  those answers, like its focus reports, are not typing. `1. Yes` trusts the folder for this
  session and writes nothing; the plugin never chooses `2.`, which adds the folder to
  `trustedFolders`. The home folder, Copilot's own folder (`COPILOT_HOME`) and `/`, a folder
  whose situation cannot be verified (`GIT_*` overrides, another working folder) and every
  other variant of the question, including one whose folder is scrolled out of sight, are
  left to the person, with the reason. A message given meanwhile is held, and typed once the
  question is gone.
- **Approving requests by itself** (`approvals.py`), as the Ona cockpit does
  (`terminal-permission.py`, `queue_permission_approvals`). A request comes from the log
  (`permission.requested`, with its operation's `intention`) and is open until the log ends it.
  One request is answered at a time: the plugin reads the box Copilot draws and sends a key only
  when its title is the request's, its question and numbered choices are whole, one `Yes`
  answers this request once and one choice is marked; it moves the mark to that `Yes`, reads the
  box again and presses Enter. The request counts as done only when the log ends it
  (`permission.completed`), and the chat then says `Qoqpit approved: <title>`; the next request
  is answered as soon as its box is drawn. A box not drawn within 8 seconds, or not matching, is
  refused, and the request tried again after 15 seconds; one still asked 90 seconds after its
  Enter is tried again too. The plugin's setting `copilot.approve` (on by default) turns it off;
  a side chat is always left to the person, and so is a session whose menu turns it off
  (`copilot.approveLeft`, a list of session ids, switched in the session's menu, which offers
  that switch for any harness whose plugin declares the settings `approve` and `approveLeft`).
- **Not signed in.** Copilot 1.0.124 says it above its message box, `Please use /login to sign in
  to use Copilot`, and of a message it cannot send, `✗ You must be logged in to send messages.
  Please run /login`, writing nothing of it in its log. The plugin reports waiting for a login
  (`login`), with where to sign in as the reason (`Sign in on <place>: run /login in GitHub
  Copilot's terminal`), and types nothing while it shows; the message Copilot did not send waits
  again in the kernel's queue (`WaitingInput.not_taken`), with those given meanwhile, and all go
  once Copilot takes messages.
- **A request left to the person** (approving turned off, a side chat) waits for a permission
  with the request's title from the log as the reason (`GitHub Copilot asks: <title>. Allow or
  refuse it in its terminal.`).
- **Permissions and stopping.** A native prompt left to the person waits for them. The plugin sends
  Ctrl+C from the working composer, or Escape from a tool permission prompt with a matching
  outstanding request. A stop needs the turn's user-initiated abort in the log. A permission
  stop also needs the matching request marked cancelled. An unconfirmed stop is refused
  without sending the key again.
- **Questions answered from the chat.** `ask_user` with one choice field (`requestedSchema`) is the
  agent's own words in the log (`plugins/copilot/questions.py`). The plugin shows it when the form
  between the last two rules has `Copilot needs information.`, the message, the field's title, the
  same choices with `Other (type your answer)`, and `… enter accept … esc cancel` below; the arrows
  reach a row and Enter accepts it. With the cursor on `Other` a field of its own follows the form
  between two rules, `❯ Type your answer...` while empty; the words typed show there, wrapped, and
  are read back from it before Enter (recorded with Copilot 1.0.118 against a local stand-in). A permission is shown only while the log has exactly one
  outstanding request and no question, from the box that ends the screen with its numbered choices
  and `esc to cancel` below; a number picks its row once the box and the request are read again.
  A form of several fields or of free text, and a question together with a permission, stay in the
  terminal. Folder trust at the start is left as above.
- **Usage and model list.** Each `session.usage_record` is counted once by its event ID.
  Copilot's input count includes cache reads and writes, so both are subtracted for fresh
  input. The record's `usage.reasoningEffort` is the reply's effort, and a record with an
  `agentId` is a subagent's. Qoqpit estimates price using its normal token rates. The plugin reads the CLI's
  `models.list` SDK request over stdio in its background job while the kernel serves, without
  opening a session; `qoqpit schema` does not run it. If the CLI can't
  provide a catalog, Qoqpit offers the native default. A model's efforts are its
  `supportedReasoningEfforts`.
- **One short question** (`one_shot.py`, `one_shot_asker.py`). `copilot -p <instructions and
  question> --model <id> --reasoning-effort <lowest> --output-format json --available-tools
  --no-custom-instructions --disable-builtin-mcps --no-ask-user --sync-session=off
  --no-auto-update --session-id <new id>`, with `COPILOT_ALLOW_PROCESS_SPAWN=0` and without
  `GH_TOKEN`, ended after 45 seconds. The model is the listed one whose output, then input,
  tokens cost least by the catalog's `billing.tokenPrices`. Copilot has no prompt mode that
  keeps no conversation, so the asker reads the reply's `session.usage_record` from the new
  conversation's log and removes its `session-state/<id>` folder; its row in
  `session-store.db`, the index Copilot searches, stays. The answer is the main agent's last
  `assistant.message`, a `session.error` its reason; Copilot reports AI credits, so no cost.
- **Changes.** The model is `/model --session <id>`, for this session only, and goes on at
  the effort the session had where it takes it. The effort is chosen in the `/model` picker
  on the row of the model in use, found by typing its id into the picker's search: ←/→ move
  the effort and stop at either end, and Enter takes the row for this session, as the
  picker's header says. Copilot writes each change to its log as `session.model_change`;
  before the first message, while it keeps no log yet (seen on 1.0.122), the line it shows,
  "Model changed from … to … (low) for this session", is the confirmation. `/config model`,
  which saves a default, is never used. A compaction is `/compact`: Copilot logs
  `session.compaction_start` and then `session.compaction_complete`, with `success`, the
  tokens before and after it (`preCompactionTokens`, `postCompactionTokens`), and an `error`
  or `outcomeReason` when it did not compact. Before the first reply there is nothing to
  compact.
- **Context** (`events.py`, as the Ona cockpit reads it). Each main `session.usage_record`
  names the request's `inputTokens` and the prompt budget, `maxPromptTokens`; a successful
  compaction leaves its `postCompactionTokens`. Copilot compacts by itself at four fifths of
  the budget.
- **Commands** (`commands.py`). Copilot's own commands are the Ona cockpit's list of what
  `copilot help commands` lists (1.0.117), those that open a menu marked. Its skills are
  those `copilot skill list --json` gives, run in the place in the session's folder under
  the `COPILOT_HOME` its `events.jsonl` is kept in: the enabled ones, a plugin's (source
  `plugin`, its path under `installed-plugins/<marketplace>/<plugin>/`) as `<plugin>:<skill>`.
  It is asked in the background the first time the commands are wanted and again once its
  answer is five minutes old; a run that fails keeps what was read before. The shape is the
  one the Ona cockpit reads; `tests/fixtures/copilot/skill-list.json` is made by hand in it.

Run the manual Linux check from the checkout after `uv sync --locked`:

```sh
env -i PATH="$PATH" LANG=C.UTF-8 .venv/bin/python -m tests.copilot_manual
```

The check uses an isolated home, an empty working folder, a private tmux socket, and
Copilot's offline mode with a scripted loopback provider. It demonstrates startup trust
waiting, messages and tool permission waiting, both stop paths, resume with the same
conversation and kind instructions, token totals, and end, through the public session API.
It also sends a message wider than the terminal, which Copilot draws over several rows.
The fixture grants trust to its own empty working folder before launch. The untrusted
folder is a separate trial. The native tool prompts are never approved. The loopback check
does not exercise GitHub sign-in, hosted inference, or the real account model catalog.

See GitHub's [CLI command reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference),
[authentication guide](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli),
and [SDK and CLI compatibility](https://docs.github.com/en/copilot/how-tos/copilot-sdk/troubleshooting/compatibility).

## Testing a harness

Every harness passes the same contract suite, `HarnessContract` in `qoqpit.testing.harnesses`. Name your harness, and a driver: the suite tells the driver what the agent does, in steps (`Takes`, `Says`, `Asks`, `Calls`, `AsksPermission`, `Returns`, `Finishes`, `Interrupted`, `Ends`, in `qoqpit.testing.fake_harness`), and the driver writes into the place what the real program would write. Its `instructions()` reads what the program actually received through its launch. The driver also reports the messages given to the agent with `received()` and the number of stops with `stops()`. The place is a `FakePlace` unless you name another.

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

`tests/contracts/test_harnesses.py` runs it for this example; its `LogDriver` is a driver to copy. A `Usage` the suite plays may name an `effort`, which the driver writes where the program records it; a harness whose program records no effort overrides the fixture `records_effort` to return `False`, and the suite then checks that it reports none.

Code built on harnesses, such as sessions or chat, is tested with `FakeHarness`, which needs no terminal and no real agent. A test plays steps on its session (`harness.session(id).play(...)`), or gives it an `answer`, the steps it plays by itself for every message it takes.

A harness whose sessions answer their agent's questions also passes `AgentQuestionsContract` in `qoqpit.testing.agent_questions`, for each kind of question it knows (the `kind` fixture's parameters). Its driver (`QuestionDriver`) makes the agent ask as the program shows and records it (`ask(kind)`, returning the question expected), changes the question, answers it in the terminal, shows a wait the harness cannot read, and reports the keys typed (`typed()`) and those an answer should type (`keys(choice, text)`). The suite checks that each question shows with the agent's choices, that two presses at once send one answer, that a choice not offered, a changed question and one answered in the terminal get no keys, and that an unreadable wait has no question. The built-in harnesses run it in `tests/test_claude_code_questions.py`, `tests/test_codex_questions.py` and `tests/test_copilot_questions.py`, on screens recorded from the real programs (`tests/fixtures/<harness>/question-*.ansi`).

# Writing a plugin

A plugin adds to Qoqpit without changing the kernel. This guide shows the kinds of contribution delivered so far: **kinds of agents**, given in both ways a plugin can give things, by files and by Python code, **places of work**, **model sources**, **indicators**, **warnings** and **lines of the set-up checklist**, given by code, and **screens**, given by files. It is all you need to read, except for a harness, which has a guide of its own: [Writing a harness plugin](harnesses.md).

## Where plugins live

A plugin is a folder holding a `plugin.toml`. The kernel finds the folders in two places when it starts:

- the built-in plugins, shipped in `src/qoqpit/plugins/`;
- your own plugins, in the `plugins` folder of the data directory: `~/.qoqpit/plugins/`, or `$QOQPIT_HOME/plugins/`.

Every plugin found is enabled. One that cannot be loaded is listed as failed, with the file and the reason, and the rest work.

## The manifest

```toml
id = "my-plugin"              # lowercase letters, digits and dashes; not "kernel" or "rpc"
name = "My plugin"
version = "0.1.0"
api = "v1"                    # the API version the plugin was written for
description = "What it is for, in one line."
module = "plugin.py"          # optional: a Python file in this folder, with setup(plugin)

[contributes.agent-kinds]     # one table per kind the plugin gives
files = ["agents/*.md"]       # optional: files read as contributions of the kind
```

Screens are written in the manifest itself, with the folder of the plugin's static files; see [A screen, by files](#a-screen-by-files).

A plugin's module may only contribute the kinds named under `contributes`.

Split a Python plugin across files with relative imports such as `from .helpers import greet`.
Each enabled plugin has its own package, so it can use the same sibling module names as another
plugin. Disabling it removes those modules, and enabling it again reads their source anew.

## A kind of agent, by a file

A kind of agent is defined by the instructions a session of that kind starts with. As a file it is a Markdown file with a short front matter, or a folder with an `AGENT.md` and reference material beside it; [Writing a kind of agent](agent-kinds.md) describes both. A person's own kinds need no plugin at all. A plugin names its kinds' files under `contributes`; a file that is not a valid kind fails the plugin, with the file and the reason.

```toml reviewers/plugin.toml
id = "reviewers"
name = "Reviewers"
version = "0.1.0"
api = "v1"
description = "Kinds of agents that review work."

[contributes.agent-kinds]
files = ["agents/*.md"]
```

```markdown reviewers/agents/code-reviewer.md
---
name: Code reviewer
description: Reviews a change for bugs and unclear code.
---
Review the change you are given. Report each bug with the line and the reason,
most serious first, and say plainly when you found none.
```

The built-in plugin `basic-agents` gives three kinds this way and names them with `files = ["agents/*.md", "agents/*/AGENT.md"]`: `general`, in one file, `helpful-assistant`, named Helpful assistant, a folder whose `AGENT.md` points to its reference file `reporting.md`, and `qoqpit-engineer`, named Qoqpit engineer, which looks after Qoqpit itself. Roles belong to the application built on Qoqpit, not to Qoqpit, so copy the Helpful assistant to write an application's own roles in its plugin.

## A kind of agent, by Python code

The module's `setup(plugin)` is called when the plugin is enabled; `setup` may also be `async`. Import only from `qoqpit.plugin_api`. A kind of agent is any object with an `id`, a `name`, a `description`, a `use` (when to use it), a `harness` (or None), an `async def instructions(self) -> str` and an `async def files(self)` giving its reference material by relative path, as described by `AgentKind` there.

```toml standup/plugin.toml
id = "standup"
name = "Stand-up"
version = "0.1.0"
api = "v1"
description = "A kind of agent that writes the day's stand-up note."
module = "plugin.py"

[contributes.agent-kinds]
```

```python standup/plugin.py
from collections.abc import Mapping
from dataclasses import dataclass

from qoqpit.plugin_api import AGENT_KINDS, ApiModel, NoParams, Plugin

QUESTIONS = ["What did you finish?", "What comes next?", "What is in the way?"]


@dataclass(frozen=True)
class StandupAgent:
    id: str = "standup"
    name: str = "Stand-up"
    description: str = "Writes the day's stand-up note from what changed."
    use: str = "Once a day, before the stand-up meeting."
    harness: str | None = None

    async def instructions(self) -> str:
        return "Write a short stand-up note answering: " + " ".join(QUESTIONS) + "\n"

    async def files(self) -> Mapping[str, bytes]:
        return {}


class Questions(ApiModel):
    questions: list[str]


def setup(plugin: Plugin) -> None:
    plugin.contribute(AGENT_KINDS, StandupAgent())

    @plugin.method("questions")
    async def questions(_params: NoParams) -> Questions:
        """The questions a stand-up note answers."""
        return Questions(questions=QUESTIONS)
```

## A place of work, by Python code

A place of work is where terminals run, short commands run and files are read: this computer, or another machine. The kernel never knows where a place is; it asks the place, and every place answers in the same way. A place is any object that follows `Place` in `qoqpit.plugin_api`, contributed to `PLACES`:

- `id` (lowercase letters, digits and dashes) and `name`, one line for people; `state()` says whether it can be reached now, and why not;
- terminals: `start(TerminalSpec)`, `terminals()`, `attach(name)`, an async context that gives an `Attachment` to `read`, `send` and `resize`, its first read being the current screen, and `end(name)`; a terminal outlives the kernel and keeps its screen after its command ends, until `end`. A place may refuse a launch with `TerminalSpec.secrets`. If it accepts them, they reach only the command's process: once the command runs, the place keeps them in no terminal's environment, no command line and no file;
- `run(command, time_limit, folder)` for a short command, stopped after its time limit;
- `prepare(launch, files, executable)` writes the files one launch needs, such as an agent's settings, into a private folder of the place and returns its path; `discard(launch)` removes it, and nothing outside that folder is written. `launch_files` checks what `prepare` is given;
- `read_file(path)` and `follow(path, from_start=...)`, which yields lines appended to a file as they come.

Every method but `state` raises `PlaceUnreachableError` when the place cannot be reached, and none of them starts a stopped machine. A command is a program and its arguments, never a shell line. Text is UTF-8 both ways.

These are all an agent's messages need: the kernel installs each session's `qoqpit-message` with `prepare`, and reads what the command leaves in the session's outbox with `follow` over the connection the place already has, writing its answers back with `prepare`, so that a place opens no port for them and is never told the kernel's address.

A plugin with work to do between requests can register one async background job with
`plugin.run(job)`. The job runs while the kernel serves and the plugin is enabled. Disabling the
plugin or shutting down cancels the job and waits for it to leave before closing the plugin or
its session API. Listing the schema does not start the job.

A place plugin can report reachability changes with `plugin.place_changed(id, state)`, so sessions show the reason while their place is unavailable. A plugin that holds resources registers async cleanup with `plugin.on_close(callback)`. The kernel runs those callbacks in reverse registration order on disable or shutdown and logs the exception type if one fails.

The built-in `local-place` plugin is the place `local`, "This computer": a tmux session per terminal, on a socket of the plugin's own in its data folder, `plugin-data/local-place/`, so a person can attach to a terminal from their own terminal:

```sh
cd ~/.qoqpit/plugin-data/local-place && tmux -u -S tmux.sock attach -t =<name>
```

A plugin's `plugin.data` is that folder, the plugin's own in the data directory, or None when the kernel keeps nothing on disk; then the local place is unreachable. The local place hands a terminal's secrets over in a file only its user can read, which a small Python step reads and removes before it runs the command with them; a file a command never took is removed when its terminal ends.

Use `plugin.store` for a plugin's durable JSON objects. `await plugin.store.write("preferences.json", values, copy=True)` replaces the file as a whole and marks it eligible for a copy of the data. Use the same `copy` value with `read` and `remove`. Each entry takes a plain filename. Files with `copy=True` are in `kept/` under the plugin's data folder. The default puts files in `private/`. Reading an absent entry returns an empty object. Both `read` and `write` report an error if an existing entry cannot be read as a JSON object. A kernel without a data directory keeps these entries in memory for the lifetime of the plugin.

## A model source, by Python code

A model source says where a session's model comes from: the harness's own login, a vendor's API with a key, a company gateway, a model served on this computer. Which one a session uses decides what it costs and whose account pays. A model source is any object that follows `ModelSource` in `qoqpit.plugin_api`, contributed to `MODEL_SOURCES`:

- `id` and `name`, as for a place; `serves(harness)` says whether it serves the harness of that id;
- `models(harness)` gives its models for the harness, each with the exact id the harness takes and a name for people. A gateway's own list of models cannot be trusted, so give the models you know it serves;
- `check(harness, place)` says whether a session of the harness in the place can use it now, and why not: signed in, key present, endpoint answering. A source that cannot be used is listed with the reason and cannot be chosen;
- `launch(harness, model)` gives what the harness must be started with: a `SourceLaunch` of `environment`, `secrets`, `options` and `files`, or None to start the harness as it is. A secret is an environment variable whose value reaches only the harness's process: no session record, method, event or log shows it. Files are written into a private folder of the place, and `{files}` in a value or an option stands for it;
- `prices(harness)` gives the list prices (`Rates`, per million tokens) of the models it knows them for, or nothing. A session's cost takes the person's own prices first, then those of the session's source, then the shipped table, so two sources may price one model differently.

Keep a key in a secret setting (`secret=True`), declared by the plugin. A harness never reads a source's settings: the kernel asks the source and hands what it gives to the harness's launch.

```toml home-model/plugin.toml
id = "home-model"
name = "Home model"
version = "0.1.0"
api = "v1"
description = "A model served on this computer, for the log agent."
module = "plugin.py"

[contributes.model-sources]
```

```python home-model/plugin.py
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from qoqpit.plugin_api import (
    MODEL_SOURCES,
    Harness,
    Model,
    Plugin,
    Rates,
    SourceCheck,
    SourceLaunch,
)


@dataclass(frozen=True)
class HomeModel:
    id: str = "home-model"
    name: str = "A model on this computer"

    def serves(self, harness: str) -> bool:
        return harness == "log-agent"

    async def models(self, harness: Harness) -> Sequence[Model]:
        return [Model("home-small", "Home small")]

    async def check(self, harness: str, place: str) -> SourceCheck:
        return SourceCheck(usable=True)

    async def launch(self, harness: str, model: str | None) -> SourceLaunch | None:
        return SourceLaunch(environment={"LOG_AGENT_ADDRESS": "http://127.0.0.1:8080"})

    def prices(self, harness: str) -> Mapping[str, Rates]:
        return {"home-small": Rates(fresh_input=0, cache_write=0, cache_read=0, output=0)}


def setup(plugin: Plugin) -> None:
    plugin.contribute(MODEL_SOURCES, HomeModel())
```

The kernel gives one source itself, `own`, the harness's own login. It adds nothing to a launch and gives the harness's own models, those it declares or those it reads in the place for the account (see [Models read in the place](harnesses.md#models-read-in-the-place)), so a person signed in to their harness needs nothing more. The built-in `endpoint-source` plugin is the source `endpoint`, an address and a key for a vendor's API or a gateway. Its page starts from the kind of endpoint (the Anthropic or OpenAI API, an AI gateway or LiteLLM proxy, another address of the Anthropic or OpenAI kind, or another endpoint), which fills in the address where it is fixed and the environment variables each harness's program reads the address and the key from (`kinds.py`); those variables show only under Advanced, each listing the kind's own (`addressVariables`, `keyVariables`) with Other… to name another. The harnesses that can use the kind are ticked with their marks, the key is kept as a secret, **Test connection** (`endpoint-source.test`) reads the endpoint's list of models with the key and says in plain words what failed, and the models are ticked from that list by name, with ids typed by hand with Other… after the ticks, `id=name` to give a name. A value of the earlier form, separated by commas, is read as it is and shown as ticked rows.

A source that always needs private environment variables sets `SourceCheck.private_environment`. The kernel checks that the place declares the `SecretPlace` capability and, for another computer, that **Carry credentials to other computers** is on. The endpoint source probes the address without a key for a local launch. On SSH, it validates the configuration and leaves reachability to the harness, which connects from the other computer. See [SSH places](ssh-places.md).

A session is created with a source and a model (`kernel.sessions.create`, `source` and `model`), and with a reasoning effort, a permission mode and an auto-compact size where its harness takes them (see [Starting a session with choices](harnesses.md#starting-a-session-with-choices)), and is resumed with the same ones. A choice it does not name comes from its harness's defaults in Settings → Default sessions (`kernel.sessionDefaults.list` and `kernel.sessionDefaults.set`); `useDefaults: false` leaves each choice not named to the harness itself. The shared settings `kernel.sessions.source` and `kernel.sessions.model` of earlier versions are the defaults of every harness that has none of its own. `kernel.modelSources.list` offers the sources of a harness for a new session in a place, in PRoot with `runInProot`, each with its models and its check. The New session window opens with the agent, place, folder, worktree and PRoot of the settings `kernel.sessions.harness`, `kernel.sessions.place`, `kernel.sessions.folder`, `kernel.sessions.worktree` and `kernel.sessions.proot` (Settings → Default sessions → All agents), which only the page reads: a start names each of them. The window offers the default model while a harness reads its models, says why they could not be read, and has them read again (`fresh`) when the person asks. A session shows the model that wrote its newest reply (`answered`) with that reply's reasoning effort (`effort`, null where its harness records none), and while that is another model than the one asked for, a warning naming both.

## An indicator and a warning in the sidebar, by Python code

The page shows small indicators above Settings: those the plugins add, such as the disk, the memory and the processor of the kernel's computer that the built-in Place state plugin measures, then what the sessions have cost, the kernel's own; each can be hidden in Settings. A plugin adds one by contributing an `IndicatorSource` from `qoqpit.plugin_api` to `INDICATORS`: an `id`, unique among the sources, and `async indicator()`, which gives an `Indicator` or None while there is nothing to show (for instance while the plugin's own setting hides it). `kernel.indicators.list` reads every source about every ten seconds while a page shows the sidebar, the plugins' in the order they load and the kernel's last; a source that fails or takes longer than five seconds is left out of that reading, so a source gives what the plugin already knows rather than measuring it then.

An `Indicator` has a `label` and a short `value` beside it, a `detail` with the figures in words for its tooltip, an optional `share` from 0 to 1 that draws a bar, and a `level`: `"warning"` colours it and needs a `meaning`, the warning in words.

A plugin warns by the sign beside Settings by contributing a `ProblemSource` to `PROBLEMS`: an `id`, unique among the sources, and `async problems()`, which gives `Problem`s, each with a `source` (`"plugin"`, or `"place"` for a warning about a place of work), an `id`, a `title` that names what it is about, an optional `reason` and the Settings `page` a click opens, the plugin's own page being its id. `kernel.problems.list` lists them after the kernel's own problems, read every thirty seconds while a page is open; a source that fails or takes longer than five seconds is left out.

```toml queue/plugin.toml
id = "queue"
name = "Queue"
version = "0.1.0"
api = "v1"
description = "Shows in the sidebar how many jobs wait."
module = "plugin.py"

[contributes.indicators]

[contributes.problems]
```

```python queue/plugin.py
from qoqpit.plugin_api import INDICATORS, PROBLEMS, Indicator, Plugin, Problem

LIMIT = 40


class Queue:
    id = "queue.waiting"

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin

    async def indicator(self) -> Indicator:
        waiting = len(await self.plugin.store.read("waiting.json"))
        full = waiting >= LIMIT
        return Indicator(
            id=self.id,
            label="Queue",
            value=str(waiting),
            detail=f"{waiting} jobs wait, of at most {LIMIT}.",
            share=waiting / LIMIT,
            level="warning" if full else "normal",
            meaning="Full, new jobs wait" if full else None,
        )


class Full:
    id = "queue"

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin

    async def problems(self) -> list[Problem]:
        if len(await self.plugin.store.read("waiting.json")) < LIMIT:
            return []
        return [Problem(source="plugin", id="queue", title="The queue is full", page="queue")]


def setup(plugin: Plugin) -> None:
    plugin.contribute(INDICATORS, Queue(plugin))
    plugin.contribute(PROBLEMS, Full(plugin))
```

## A line of the set-up checklist, by Python code

Settings → Set-up lists what Qoqpit needs or can use, each line ready, missing, broken or unknown, with why and what to do: each harness, each place, the copy of the data outside this computer, the voice on this device, and what each plugin asks for. A plugin adds its own by contributing a `SetupSource` from `qoqpit.plugin_api` to `SETUP`: an `id`, unique among the sources, and `async lines()`, which gives `SetupLine`s. `kernel.setup.list` reads every source each time the page is shown or checked again, and the warning sign by Settings every thirty seconds, so a source checks only what costs nothing: a setting, a file present, a program on the `PATH` (`find_program`, which runs nothing). It calls no model, opens no connection, starts no sign-in and writes nothing. A source that fails or takes longer than five seconds gets one line that says so.

A `SetupLine` has an `id`, a `title`, a `state`, a `reason` in words (what was found), a `todo` (what to do, or None) and an optional `button`, a `SetupButton` with its `label` and the Settings `page` it opens or a `url`. `missing` is for what is not set up or not there, which is no fault; `broken` for what was set up and fails, which the warning sign by Settings lists; `unknown` for what cannot be told for free. The kernel sets `group` and `owner`.

```toml tickets/plugin.toml
id = "tickets"
name = "Tickets"
version = "0.1.0"
api = "v1"
description = "Reads the open tickets with a token."
module = "plugin.py"

[contributes.setup]
```

```python tickets/plugin.py
from qoqpit.plugin_api import SETUP, Plugin, Setting, SetupButton, SetupLine

TOKEN = Setting(
    name="token",
    value_type=str,
    default="",
    label="Token",
    description="The token the tickets are read with.",
    secret=True,
)


class TicketsSetup:
    id = "tickets"

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin
        self.token = plugin.setting(TOKEN)

    async def lines(self) -> list[SetupLine]:
        line = SetupLine(id="tickets.token", title="Tickets token", state="ready", reason="Set.")
        if self.plugin.value(self.token):
            return [line]
        missing = line.model_copy(
            update={
                "state": "missing",
                "reason": "No token is set, so no ticket is read.",
                "todo": "Set the token in the settings of Tickets.",
                "button": SetupButton(label="Open its settings", page="tickets"),
            }
        )
        return [missing]


def setup(plugin: Plugin) -> None:
    plugin.contribute(SETUP, TicketsSetup(plugin))
```

The kernel's own lines come from the parts' contracts: a harness's from `CheckedHarness` (see [What it finds on this computer](harnesses.md#what-it-finds-on-this-computer)); a place's from what it knows without connecting (`PassiveListing`) or its `state()`, ready when reached, broken when it cannot be reached while a session works in it or it told the kernel its state, missing while nothing uses it, and unknown while its machine is not running, which is not woken; the data copy's from `kernel.copies.status`. The voice's line is the page's, from this browser's speech.

## A voice engine, by Python code

Settings → Voice offers the browser's own speech and the cloud services the page reaches with this device's key; a plugin adds an engine that runs on the kernel's computer, such as the built-in Local voice, by contributing a `VoiceEngine` from `qoqpit.plugin_api` to `VOICE_ENGINES`. It has an `id`, unique among the engines and kept in `kernel.voiceSpeaker` and `kernel.voiceWriter` when chosen, a `name`, whether it `speaks` (reads aloud) and `listens` (writes down), and its `voices()`, `EngineVoice`s with an `id`, a `name` that says whose voice it is, a `language` (`pl` or `en`), at most one `is_default` per language and, where it knows it, a `gender` (`woman` or `man`), by which the page offers a woman's and a man's voice before the person chooses them. `state()` gives why it cannot be used yet, a sentence such as while it installs, or None; it is read each time the page lists the engines, so it costs nothing, and the page uses the browser meanwhile and says why. `prepare()`, called when the person chooses the engine, starts what it needs and returns at once: a long install runs in the plugin's background job (`plugin.run`). `speak(text, language, voice)` gives a WAV recording of one part, a sentence or a few, in a voice of the language or its default for None; `transcribe(audio, language)` gives the words of one phrase's recording, WAV at 16 kHz from the page. Both raise `VoiceEngineError` with the reason, which the page shows while the browser takes over.

```toml quiet-voice/plugin.toml
id = "quiet-voice"
name = "Quiet voice"
version = "0.1.0"
api = "v1"
description = "Reads every part as a moment of silence, to try a voice engine."
module = "plugin.py"

[contributes.voice-engines]
```

```python quiet-voice/plugin.py
import io
import wave

from qoqpit.plugin_api import VOICE_ENGINES, EngineVoice, Plugin, VoiceLanguage


class QuietVoice:
    id = "quiet"
    name = "Quiet"
    speaks = True
    listens = False

    def state(self) -> str | None:
        return None

    def voices(self) -> list[EngineVoice]:
        return [
            EngineVoice(id="cisza", name="Cisza", language="pl", is_default=True),
            EngineVoice(id="hush", name="Hush", language="en", is_default=True),
        ]

    async def prepare(self) -> None:
        pass

    async def speak(self, text: str, language: VoiceLanguage, voice: str | None) -> bytes:
        out = io.BytesIO()
        with wave.open(out, "wb") as sound:
            sound.setnchannels(1)
            sound.setsampwidth(2)
            sound.setframerate(16000)
            sound.writeframes(b"\0\0" * 80 * min(len(text), 200))
        return out.getvalue()

    async def transcribe(self, audio: bytes, language: VoiceLanguage) -> str:
        return ""


def setup(plugin: Plugin) -> None:
    plugin.contribute(VOICE_ENGINES, QuietVoice())
```

The Local voice (`plugins/local_voice`) is a fuller example: it installs its models' own Python in the user's cache in the background, apart from Qoqpit's environment and data, and runs them in a server on 127.0.0.1 that stops with the kernel.

## A screen, by files

A screen is a page of the plugin's own, shown in the page of Qoqpit in one of two places: a **tab in the sidebar** (`place = "sidebar"`), which opens the screen in the main area, or a **view of the chosen session** (`place = "session"`), offered beside its chat. A screen is plain HTML, CSS and JavaScript among the plugin's static files, the folder `static` names; the kernel serves them at `/plugins/<plugin id>/` while the plugin is enabled, and only files ending in `.html`, `.css`, `.js`, `.mjs`, `.json`, `.svg`, `.png`, `.jpg`, `.webp` and `.woff2`. Each screen is declared in the manifest: an `id` unique among every plugin's screens, a `title` of one line, an optional `icon` (an SVG drawing among the static files, drawn in the colour of the text around it), its `place` and its `entry`, the HTML file the screen opens.

```toml overview/plugin.toml
id = "overview"
name = "Overview"
version = "0.1.0"
api = "v1"
description = "A tab listing every session, and a view of the chosen one."
static = "web"

[[contributes.screens.entries]]
id = "overview"
title = "Overview"
icon = "overview.svg"
place = "sidebar"
entry = "overview.html"

[[contributes.screens.entries]]
id = "overview-details"
title = "Details"
place = "session"
entry = "details.html"
```

A screen runs in a frame of its own, sandboxed: it cannot read or restyle the page, and an error in it leaves the rest of the page working, as does an endless loop where the browser runs the frame in a process of its own, as desktop Chrome does. A screen connects to the page through the client; one that has not connected ten seconds after it was shown, or stops answering for ten seconds, is closed with its reason and a button that loads it again. It loads only its own plugin's files and the client module: no inline scripts or styles, no other plugin's files, nothing from another site. A plugin that needs another site names it in the manifest, `sites = ["https://cdn.example.com"]`; such a plugin starts disabled until the person enables it.

The kernel serves a screen's entry with its own stylesheets and module scripts, the client's too, put into it, each allowed by its hash and nothing more. The screen's frame sends no credentials, so behind an address that asks for sign-in, such as Ona's, a file it asks for itself is refused; the entry, which the page opens, is all it needs to start. Write its scripts as modules that import each other by written names (`import { words } from './words.js'`), keep a stylesheet's addresses relative to the entry's folder, and read data through the client: behind such an address, pictures, fonts and files a screen loads by address do not arrive.

A screen reaches the kernel only through the public API, by the client module the kernel serves at `/screen-client.js`. `await connect()` gives the client:

- `call(method, params)` calls a method of the public API, the kernel's or a plugin's, and rejects with a `ScreenError` (`code`, `message`, `reason`);
- `on(topic, handler)` subscribes to an event topic; `onReady(handler)` is called after the page connected to the kernel again, when events may have been missed;
- `session`, the chosen session or null, and `onSession(handler)` for its changes;
- `theme`, `{ name, tokens }`, and `onTheme(handler)`. The client gives the screen's document the page's theme: `data-theme` on its root element and every token of the page as a custom property, so `var(--surface)`, `var(--text)` and `var(--font-sans)` follow the page in the light and the dark theme and its text size;
- `selectSession(id)`, `openNote(id)` and `showMessage(text)`, the only things a screen may ask of the page. A message is shown with the screen's title.

```html overview/web/overview.html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Overview</title>
<link rel="stylesheet" href="screen.css">
<script type="module" src="overview.js"></script>
</head>
<body>
<h1>Every session</h1>
<ul id="sessions"></ul>
</body>
</html>
```

```javascript overview/web/overview.js
import { connect } from '/screen-client.js';

const qoqpit = await connect();
const list = document.getElementById('sessions');

async function draw() {
  const { sessions } = await qoqpit.call('kernel.sessions.list');
  list.replaceChildren(...sessions.map((session) => {
    const button = document.createElement('button');
    button.textContent = `${session.name}: ${session.state}`;
    button.addEventListener('click', () => qoqpit.selectSession(session.id));
    const item = document.createElement('li');
    item.append(button);
    return item;
  }));
}

await qoqpit.on('kernel.sessions.changed', draw);
qoqpit.onReady(draw);
await draw();
```

```html overview/web/details.html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Details</title>
<link rel="stylesheet" href="screen.css">
<script type="module" src="details.js"></script>
</head>
<body>
<h1 id="name">No session chosen</h1>
<p id="folder"></p>
<button type="button" id="tell">Tell me the folder</button>
</body>
</html>
```

```javascript overview/web/details.js
import { connect } from '/screen-client.js';

const qoqpit = await connect();

async function draw(chosen) {
  if (chosen === null) return;
  const session = await qoqpit.call('kernel.sessions.get', { id: chosen.id });
  document.getElementById('name').textContent = session.name;
  document.getElementById('folder').textContent = session.folder;
}

document.getElementById('tell').addEventListener('click', () => {
  if (qoqpit.session) qoqpit.showMessage(`The folder is ${qoqpit.session.folder}`);
});
qoqpit.onSession(draw);
await draw(qoqpit.session);
```

```css overview/web/screen.css
body {
  margin: 0;
  padding: var(--space-9);
  background: var(--surface);
  color: var(--text);
  font: var(--text-base) / var(--leading) var(--font-sans);
}
h1 { margin: 0 0 var(--space-6); font-size: var(--text-xl); }
ul { margin: 0; padding: 0; list-style: none; }
button {
  font: inherit;
  margin: var(--space-1) 0;
  padding: var(--space-3) var(--space-6);
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
  background: var(--surface-raised);
  color: var(--text);
}
```

```svg overview/web/overview.svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="black" stroke-width="2"><path d="M4 6h16M4 12h16M4 18h10"/></svg>
```

## The plugin's own methods and events

`plugin.method(name)` declares the method `<plugin id>.<name>` in the public API, here `standup.questions`. The handler takes one parameter, an `ApiModel` with the named params (`NoParams` for none, named `_params` since it is unused), and returns the result type; its type hints are the method's types and its docstring's first paragraph is the method's summary. Add a second parameter `caller: Caller` when the method needs to know its caller. Raise `RpcError(code, message)` for an error the caller should see.

WebSocket calls run concurrently. Closing the socket cancels its pending handlers by default. Declare a write with `plugin.method(name, finish_on_disconnect=True)` if it must finish after the socket closes.

`plugin.topic(name, Payload, summary)` declares the event topic `<plugin id>.<name>`, and `plugin.publish(name, payload)` publishes on it. `await plugin.call(method, params)` calls any method of the public API, the kernel's or another plugin's; a plugin reaches others only that way. A plugin that needs to read something in a place, as the Place state plugin reads a place's disk, runs a short command there with `kernel.places.run`, which refuses a machine that does not run rather than start it.

Methods and events appear in the published schema (`rpc.discover`) under the plugin's id while it is enabled. The schema committed in the repository holds only the kernel's and the built-in plugins' methods.

## Settings

`plugin.setting(Setting(name=..., value_type=..., default=..., label=..., description=...))` declares the setting `<plugin id>.<name>`. Its type is `bool`, `int`, `float` or `str`. Optional fields: `choices` (the allowed values) and `choice_labels` (what the list shows for each); `minimum` and `maximum` (the range of an integer or a number); `order` (its place on the plugin's settings page, the smaller first, then in the order declared); `section` (the title of the section of the page it is drawn in, the sections in the order of their first setting); `items`, for a string that holds a JSON list, a `SettingList` from `qoqpit.plugin_api`: what one item is called, its `ItemField`s (name, label, whether a number or optional, an example), its `shape` (`objects`, a list of objects; `strings`, a list of strings with one field; `keyed`, an object keyed by the first field) and the `place` an item gives, such as `ssh-{id}`, so that the page edits it as rows and lists the place's item on the Places page; `scope="device"` for a choice that belongs to one browser or app; `secret=True` for a key no client may ever read back; `listed=False` for one the settings page does not draw; `offered="<method>"` for a string chosen from what the plugin's method of that name finds at the time, such as the images installed, which answers an `OfferedValues` (`values`, each an `OfferedValue` with its `label` and an optional `mark`, the address of a drawn logo, and `reason`, in plain words, when nothing could be found); with `items` of the `strings` shape, the values found are ticked, each with its mark; `typed=True` for an offered setting that may also be typed by hand: its list, or its ticks, ends with Other…, which opens a field in the same row; `advanced=True` for one few people change, drawn only under Advanced; `checker="<method>"` with `checker_label` (by default Check) for a button that runs the plugin's method of that name, which answers a `CheckResult` (`ok` and `text`, in plain words). The page draws every listed setting on a page named after the plugin, with a control chosen from the description: a switch, a segmented control for a choice of up to three or a list for more, a number field with its range, a text field, a list of what an offered setting's method finds (keeping the current value), boxes to tick for an offered list, rows of items, or for a secret only whether it is set, with Show while a new value is typed; a check's button and what it found are on the setting's row, and Advanced is folded at the foot of the page. A plugin that gives a harness has no page of its own: its settings are drawn on that harness's page of Settings → Default sessions, under Agent settings where their section has no title. `plugin.apply_at_once(*settings)` sets the plugin up again whenever one of them changes, so that a change needs no restart. The person and the page reach it through `kernel.settings.list`, `get`, `set` and `reset`, and see each change on `kernel.settings.changed`. `plugin.value(setting)` reads its current value with its type, and `plugin.watch(setting, watcher)` calls `watcher(value, device)` on every change. The name `enabled` is the kernel's (see below).

```toml greeting/plugin.toml
id = "greeting"
name = "Greeting"
version = "0.1.0"
api = "v1"
description = "Greets in the language the person chose."
module = "plugin.py"
```

```python greeting/plugin.py
from qoqpit.plugin_api import ApiModel, NoParams, Plugin, Setting

WORDS = {"English": "Hello", "Polski": "Cześć"}


class Greeting(ApiModel):
    text: str


def setup(plugin: Plugin) -> None:
    language = plugin.setting(
        Setting(
            name="language",
            value_type=str,
            default="English",
            label="Language",
            description="The language of the greeting.",
            choices=tuple(WORDS),
        )
    )

    @plugin.method("greet")
    async def greet(_params: NoParams) -> Greeting:
        """A greeting in the chosen language."""
        return Greeting(text=WORDS[plugin.value(language)])
```

While the plugin is disabled, its settings are not listed; their stored values come back when it is enabled.

## Enabling and disabling

`kernel.plugins.list` lists every plugin found, with its state (`enabled`, `disabled` or `failed`), the reason for a failure, the kinds its manifest names and what it gives; the page shows the same list in its settings window, with a switch for each plugin. `kernel.plugins.disable` withdraws its contributions, methods and topics at once; `kernel.plugins.enable` reads it from its folder again and brings them back, so a fixed plugin can be enabled without a restart. Each change is published on `kernel.plugins.changed`. The kernel keeps a plugin's enabled state in its setting `<plugin id>.enabled`, so a disabled plugin stays disabled after a restart; a write of that setting through `kernel.settings.set` takes effect at the next start.

## Testing a kind of agent

Every kind of agent passes the same contract suite. Name your implementation in a subclass of `AgentKindContract`:

```python
import pytest

from qoqpit.plugin_api import AgentKind
from qoqpit.testing.agent_kinds import AgentKindContract


class TestStandupAgent(AgentKindContract):
    @pytest.fixture
    def kind(self) -> AgentKind:
        return StandupAgent()
```

The suite checks the contract only. In this repository, `uv run pytest tests/contracts` runs it for every implementation.

## Testing a voice engine

Every voice engine passes `VoiceEngineContract` from `qoqpit.testing.voice_engines`, which asks it to get ready, waits for its `state` to clear, reads each language in each voice and writes down a recording. Name the engine in the `engine` fixture; one that installs something gets a stand-in for what it installs there. `FakeVoiceEngine` reads every part as silence and hears the words it is given.

## Testing a model source

Every model source passes `ModelSourceContract` from `qoqpit.testing.model_sources`. Name the source, and the id of a harness it serves when that is not the fake harness, `fake`; a source that reads its settings from its kernel names that kernel too, in the `kernel` fixture:

```python
class TestHomeModel(ModelSourceContract):
    @pytest.fixture
    def source(self) -> ModelSource:
        return HomeModel()

    @pytest.fixture
    def served(self) -> str:
        return "log-agent"
```

`FakeModelSource` is a source with an address, a key and models of its own, for testing code that uses a source; give it a `reason` to make its check fail.

## Testing a place

Every place passes `PlaceContract` the same way. Besides the place, it takes `files`, a `PlaceFiles` that writes, appends to and replaces files in a folder of the place, so that the suite can check `read_file` and `follow`:

```python
class TestMyPlace(PlaceContract):
    @pytest.fixture
    def place(self) -> Place:
        return MyPlace()

    @pytest.fixture
    def files(self, tmp_path: Path) -> PlaceFiles:
        return MyPlaceFiles(tmp_path)
```

`FakePlace` from `qoqpit.testing.places` is a place in memory for testing code that uses a place: its terminals echo what is typed, `run` knows `echo`, `sleep`, `true` and `false` and keeps each command in `runs`, and a test gives it files with `write_file`, `append_file` and `replace_file`. A test of a real place starts its tmux, or anything else, only in the test's temporary folder.

### Optional place lifecycle

A cloud place supplies the `ManagedPlace` protocol in addition to `Place`. Its
`machine` snapshot gives the phase, when it changed, and whether the kernel's
location protects it from stop and delete. The lifecycle `change` method is
separate from `Place.start`, which starts a terminal. Place reads and connections
must leave the machine powered off when it is stopped.

Register the factory under `[contributes.lifecycle-providers]` and contribute it
as `LIFECYCLE_PROVIDERS`. The provider's `create` names a new place and registers
it under `PLACES` as soon as the provider gives it an ID. Call
`plugin.phase_changed(place)` when the place appears or changes phase. Use
`LifecycleContract` from `qoqpit.testing.place_lifecycle` alongside `PlaceContract`.

The page's **New place** offers every provider whose `info()` carries a `PlaceForm`: its
kind, a short summary, one of the drawings `computer`, `cloud`, `remote` or `container`,
and its fields. The field `name` is the place's name; every other field arrives in
`MachineDescription.options` under its key, and an empty one is left out. Refuse what the
provider cannot use with `LifecycleError`, whose reason the page shows with the `kind`,
`count` and `limit` given. A provider that only adds a place it reaches, such as a
computer over SSH, returns a place that is not a `ManagedPlace`.

A place says what it is with the `DescribedPlace` protocol: its `about` is a `PlaceAbout`
with its kind, drawing and a line of detail. `own=True` marks the kernel's own computer,
which is never stopped or deleted. `delete` names the delete action and its effect, and is
set only for a place Qoqpit made; without it the kernel refuses to delete the place. A place
that is not a machine is deleted through `RemovablePlace.remove`, which forgets it. The
page names no kind of place: everything it shows of one comes from `about` and the form.
Add `FormContract` to the provider's tests with a `description` fixture that it accepts.

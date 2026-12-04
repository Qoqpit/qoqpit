# Writing a plugin

A plugin adds to Qoqpit without changing the kernel. This guide shows the kinds of contribution delivered so far: **kinds of agents**, given in both ways a plugin can give things, by files and by Python code, and **places of work**, given by code. It is all you need to read, except for a harness, which has a guide of its own: [Writing a harness plugin](harnesses.md).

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

A plugin's module may only contribute the kinds named under `contributes`.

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
- terminals: `start(TerminalSpec)`, `terminals()`, `attach(name)`, an async context that gives an `Attachment` to `read`, `send` and `resize`, its first read being the current screen, and `end(name)`; a terminal outlives the kernel and keeps its screen after its command ends, until `end`;
- `run(command, time_limit, folder)` for a short command, stopped after its time limit;
- `prepare(launch, files, executable)` writes the files one launch needs, such as an agent's settings, into a private folder of the place and returns its path; `discard(launch)` removes it, and nothing outside that folder is written. `launch_files` checks what `prepare` is given;
- `read_file(path)` and `follow(path, from_start=...)`, which yields lines appended to a file as they come.

Every method but `state` raises `PlaceUnreachableError` when the place cannot be reached, and none of them starts a stopped machine. A command is a program and its arguments, never a shell line. Text is UTF-8 both ways.

The built-in `local-place` plugin is the place `local`, "This computer": a tmux session per terminal, on a socket of the plugin's own in its data folder, `plugin-data/local-place/`, so a person can attach to a terminal from their own terminal:

```sh
cd ~/.qoqpit/plugin-data/local-place && tmux -u -S tmux.sock attach -t =<name>
```

A plugin's `plugin.data` is that folder, the plugin's own in the data directory, or None when the kernel keeps nothing on disk; then the local place is unreachable.

## The plugin's own methods and events

`plugin.method(name)` declares the method `<plugin id>.<name>` in the public API, here `standup.questions`. The handler takes one parameter, an `ApiModel` with the named params (`NoParams` for none, named `_params` since it is unused), and returns the result type; its type hints are the method's types and its docstring's first paragraph is the method's summary. Add a second parameter `caller: Caller` when the method needs to know its caller. Raise `RpcError(code, message)` for an error the caller should see.

`plugin.topic(name, Payload, summary)` declares the event topic `<plugin id>.<name>`, and `plugin.publish(name, payload)` publishes on it. `await plugin.call(method, params)` calls any method of the public API, the kernel's or another plugin's; a plugin reaches others only that way.

Methods and events appear in the published schema (`rpc.discover`) under the plugin's id while it is enabled. The schema committed in the repository holds only the kernel's and the built-in plugins' methods.

## Settings

`plugin.setting(Setting(name=..., value_type=..., default=..., label=..., description=...))` declares the setting `<plugin id>.<name>`. Its type is `bool`, `int`, `float` or `str`. Optional fields: `choices` (the allowed values); `scope="device"` for a choice that belongs to one browser or app; `secret=True` for a key no client may ever read back. The person and the page reach it through `kernel.settings.list`, `get`, `set` and `reset`, and see each change on `kernel.settings.changed`. `plugin.value(setting)` reads its current value with its type, and `plugin.watch(setting, watcher)` calls `watcher(value, device)` on every change. The name `enabled` is the kernel's (see below).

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

`kernel.plugins.list` lists every plugin found, with its state (`enabled`, `disabled` or `failed`), the reason for a failure, and what it gives. `kernel.plugins.disable` withdraws its contributions, methods and topics at once; `kernel.plugins.enable` reads it from its folder again and brings them back, so a fixed plugin can be enabled without a restart. Each change is published on `kernel.plugins.changed`. The kernel keeps a plugin's enabled state in its setting `<plugin id>.enabled`, so a disabled plugin stays disabled after a restart; a write of that setting through `kernel.settings.set` takes effect at the next start.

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

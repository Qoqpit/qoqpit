# Writing a kind of agent

A kind of agent is a specialised agent: an analyst, a reviewer, a planner, or anything an application needs. It is data, not code: instructions in a Markdown file with a short header. Adding one needs no change to Qoqpit and no plugin.

## Where kinds live

- **Your own kinds** are files in the `agent-kinds` folder of the data directory: `~/.qoqpit/agent-kinds/`, or `$QOQPIT_HOME/agent-kinds/`. Drop a file there and it is listed within a second, without a restart; change or remove it and the list follows.
- **A plugin's kinds** are files named in its manifest, under `[contributes.agent-kinds]` (see [Writing a plugin](plugins.md)). A kind that needs code is a plugin's Python object; the same guide shows one.

The built-in plugin `analyst` gives the kind Analyst: it finds out what is going on, talks it through and writes the issues, starting no work. The built-in plugin `basic-agents` gives two kinds. `helpful-assistant`, named Helpful assistant, in `src/qoqpit/plugins/basic-agents/agents/helpful-assistant/`, is a kind with reference material: a generic assistant for one person whose `AGENT.md` points to its one reference file, `reporting.md`. It is a worked example to copy, and names its icon, `assistant`. Roles belong to the application built on Qoqpit, not to Qoqpit, so copy the Helpful assistant to write an application's own roles. The other, `qoqpit-engineer`, named Qoqpit engineer, with the icon `wrench`, looks after Qoqpit itself: it finds out why Qoqpit misbehaves, from the running kernel's API, data folder, log and code, and changes Qoqpit when the person asks, tested in a scratch kernel; it learns where Qoqpit runs from `kernel.whereabouts`, and its reference files say how to reach the API and start a scratch kernel.

## A kind in one file

```markdown reviewer.md
---
name: Code reviewer
description: Reviews a change for bugs and unclear code.
use: When a change is ready and before it is merged.
---
Review the change you are given. Report each bug with the file, the line and the
reason, the most serious first, and say plainly when you found none.
```

Between the `---` lines is the header, one `key: value` per line:

| Key | | |
|---|---|---|
| `name` | required | One line for people. |
| `description` | optional | What the kind does, in one line. |
| `use` | optional | When to use it, in one line. |
| `harness` | optional | The harness a session of this kind starts in when the person names none, such as `claude-code`. |
| `start` | optional | The first message a new session of the kind is given when whoever starts it gives none, so that the agent opens the conversation. It shows in the chat as the person's message. |
| `icon` | optional | The icon that marks its sessions in the page's session list, by name: `assistant`, `book`, `brain`, `chart`, `chat`, `code`, `eye`, `plan`, `review`, `search`, `shield`, `test`, `wrench` or `write`. Without it, or with a name the page does not ship, its sessions get the plain icon. |
| `id` | optional | Lowercase letters, digits and dashes, starting with a letter. Without it, the id is the file's name without `.md`. |

Everything after the header is the instructions the session starts with. No other keys are taken. A kind given by Python code names its icon with an `icon` attribute (`AgentKindIcon`).

## A kind with reference material

A kind can bring files the agent reads when it needs them: a style guide, a checklist, examples. Make the kind a folder: its instructions go into `AGENT.md`, and every other file in the folder is reference material. The id is the folder's name.

```markdown release-notes/AGENT.md
---
name: Release notes
description: Writes the release notes of a version from its merged changes.
use: When a version is about to be released.
---
Write the release notes of the version you are given, from the changes merged since
the previous one. Follow the style guide in your reference material.
```

```markdown release-notes/style.md
# Release notes style

One line per change, the person's gain first. Group them under Added, Changed and Fixed.
```

Hidden files are left out. A kind's reference material is at most 1 MB.

## When a file is wrong

A file whose header cannot be read is listed with the state `failed` and the reason, such as a missing name or an unknown key, and every other kind works. A kind of yours whose id a plugin already gives, or another file of yours, fails the same way. Fix the file and it is read again.

## Starting a session in a kind

`kernel.sessions.create` takes `kind`, the kind's id; the page's New session form offers the kinds ready to start under Kind of agent, after None, each with its icon and its description, and choosing a kind that names its harness chooses that agent, which the person may change again. The form's First message is `kernel.sessions.create`'s `message`, given to the agent once it runs. The harness may be left out when the kind names one; a harness named in the call wins. The instructions reach the agent through its harness, each harness in its own way, and the kind's files are handed to the session's place, wherever the agent runs: a folder of the place holding the instructions as `instructions.md` and the reference material under `reference/`.

A session keeps the kind it started in and the version of its instructions. When the kind's file changes later, a resumed session still starts with the instructions and the reference material it started with; `kernel.sessions.instructions` shows them. A new session takes the kind as it is now.

Qoqpit appends a short guide to the launch instructions for each of `qoqpit-note`, `qoqpit-message` and `qoqpit-page` that it installs for the session: all three in the local place, `qoqpit-message` and `qoqpit-page` in an SSH, Ona or container place, where they reach Qoqpit through the place's own connection. Authors can leave the command descriptions to Qoqpit. A session always resumes with the guidance it started with. Start a new session to get the message guide if the earlier session started before it was added. The session and kind instructions API methods show the kind's text.

## The API

- `kernel.agentKinds.list`: every kind, with its header (`icon` only when it names one), the plugin that gives it (none for your own), its file, and its state with the reason when it failed.
- `kernel.agentKinds.get`: one kind, with its instructions, the paths of its reference material and its version.
- `kernel.agentKinds.instructions`: only the instructions.
- `kernel.agentKinds.changed`: an event with the whole list, whenever it changes.

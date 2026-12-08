# qoqpit

Qoqpit is a minimal kernel for building agent-based applications. It runs agent sessions here and over SSH, lets agents message each other, and lets you define specialised agents by their instructions. The kernel provides the page, settings and voice. Plugins add features such as **Tasks**, which starts and queues agent sessions from assigned GitHub issues. The [task board](https://github.com/mariusz-sieraczkiewicz/qoqpit/wiki) tracks ongoing work.

## Run it

Qoqpit needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). From a checkout:

```sh
uv tool install .
qoqpit serve
```

The kernel listens on `127.0.0.1:7800` by default. Set the IP address with `--host` or `QOQPIT_HOST` and the port with `--port` or `QOQPIT_PORT`. Command-line options take precedence over environment variables. Ctrl+C or SIGTERM stops it. Its data lives in `~/.qoqpit`, or in the directory named by `QOQPIT_HOME`.

Open `http://127.0.0.1:7800/` for the page: the sessions on the left, where a session is created and ended, and the chosen session on the right. It follows the system's light or dark theme, or the one chosen at the bottom of the sidebar, and connects again by itself when the kernel restarts.

To start an agent from a GitHub issue, [set up the Tasks queue](docs/tasks.md).

To run sessions on another Linux computer, [configure an SSH place](docs/ssh-places.md).

To keep Qoqpit data outside this computer, [configure and restore a Git backup](docs/data-copy.md).

### Open Qoqpit through a private Ona port

Choose a port free both in the environment and in Ona's Ports view. Set `ONA_BIND_IP` to an environment IP address reachable by the Ona gateway. Keep direct access to the listener restricted to the gateway and the environment. The gateway connects from outside loopback and terminates HTTPS.

```sh
port=17800
ona environment port open "$port" --admission creator_only --protocol http --name qoqpit
```

The explicit `creator_only` admission makes the port open fail if the runner cannot enforce private access. Once the port is open, copy its HTTPS origin from the environment's Ports view. Use the scheme, host and any port shown, and omit any path, query or fragment.

```sh
origin='https://your-qoqpit-port.example'
qoqpit serve --host "$ONA_BIND_IP" --port "$port" --browser-origin "$origin"
```

Open the HTTPS URL as the environment creator. Ona authenticates clients to the shared port. Qoqpit uses the exact HTTPS origin for browser API requests, the WebSocket and plugin screens, independently of forwarded headers. You can also set the origin with `QOQPIT_BROWSER_ORIGIN`. Close the shared port with `ona environment port close "$port"` when you finish or if Qoqpit fails to start.

See [Ona port sharing](https://ona.com/docs/ona/integrations/ports) for runner and network requirements.

## The API

One API serves the page, other programs and plugins: JSON-RPC 2.0 over `POST /api/v1`, and over the WebSocket `/api/v1/ws`, which also carries events.

```sh
curl -d '{"jsonrpc":"2.0","id":1,"method":"kernel.info"}' http://127.0.0.1:7800/api/v1
# {"jsonrpc":"2.0","id":1,"result":{"name":"qoqpit","version":"0.1.0","apiVersion":"v1"}}
```

`rpc.discover` returns the description of every method and event topic ([OpenRPC](https://open-rpc.org)); `qoqpit schema` prints it and `schema/openrpc-v1.json` is its committed copy. On the WebSocket, `kernel.subscribe` with `topics` (and, when reconnecting, `after`, the last sequence number seen, with `run`, the run of the kernel the subscription's result named) delivers `kernel.event` notifications with a topic, a sequence number and a payload; when the missed events are no longer kept, or the kernel has started again since, its result says `reload`.

The kernel takes requests without an `Origin` header (programs) and from its own page; a page from any other origin is refused. A WebSocket client that falls 256 messages behind is disconnected with a reason; the kernel keeps at most 1000 events, of at most 4 MiB together, for clients that reconnect.

A WebSocket can run up to 32 requests at once, counting each member of a batch. Replies to separate requests may arrive in any order and carry the request's JSON-RPC id. Going over the limit closes the connection with a reason. Closing the connection cancels pending reads. Accepted writes such as starting a session, sending a message or saving a note finish and can be seen after reconnecting.

Settings are read and written through the same API. `kernel.settings.list` returns every declared setting with its type, default, label, description and current value. `kernel.settings.get`, `kernel.settings.set` and `kernel.settings.reset` take its `key`. A value that does not fit the setting's type is refused with the reason. Each change is published as a `kernel.settings.changed` event. A device setting (one browser or app only) needs the `device` id the client chooses. A change of it goes only to the clients that named that device in `kernel.subscribe`, live and when replayed. A secret is never sent back, by a read or by an event; `isSet` says whether one is stored. Settings are kept in `settings.json` and secrets in `secrets.json`, both readable by the owner only.

Terminals are reached the same way wherever they run. `kernel.terminals.list` lists the terminals of every place, and every place, with the reason one cannot be reached; `kernel.terminals.start` and `kernel.terminals.end` start and end one, and each change is published as `kernel.terminals.changed`. `kernel.terminals.send` types bytes into a terminal, in the order requests arrive, and `kernel.terminals.resize` resizes it to the most recent size asked for. When a resize changes the size, `kernel.terminals.resized` gives the terminal and its confirmed dimensions. On the WebSocket, `kernel.terminals.watch` delivers `kernel.terminals.output` notifications: the whole current screen first (`screen`), then output as it comes. Bytes travel as standard base64. A client that falls behind costs the kernel at most one screen of 2 MiB and 1 MiB of output per watched terminal; the kernel then drops that client's backlog and sends it the current screen again once it reads, while other clients are not slowed. A larger screen is not sent (`screenTooLarge`).

Sessions are the agents the kernel runs: one agent, in one harness, in one place, with a name. `kernel.sessions.create` takes the `harness`, the `place` and the working `folder`, and optionally a `name`, a `kind` of agent, whose instructions it starts with and whose harness it takes when none is named, and a first `message`. `kernel.sessions.list` and `kernel.sessions.get` give each session with its state: `starting`, then the harness's own (`working`, `idle`, `waiting` for the person, with `waitingFor`), `interrupted` while its agent does not run, `unknown` while the kernel cannot tell whether it runs (both with the `reason`), and `ended`. `kernel.sessions.rename`, `kernel.sessions.resume`, `kernel.sessions.end` and `kernel.sessions.remove` take its `id`; every change is published on `kernel.sessions.changed`, and a removal on `kernel.sessions.removed`. The records are kept in `sessions.json` and outlive the kernel: when it starts again, a session whose agent still runs is opened again, one whose agent stopped is interrupted, and one whose place or harness does not answer is unknown. Resuming starts the agent again in the session's own conversation, or follows it again when it is found to run after all; it is refused, with the reason, while the session is unknown and while another session runs that conversation or may still run it, so two agents never run one conversation. An interrupted session says why it cannot be resumed now in `resumeRefused`: its folder, worktree or harness login gone, its machine stopped, or another session running its conversation. A session whose agent ran when the kernel or its machine stopped is resumed by itself once they start again, once, while the setting `kernel.sessions.autoResume` is on; one whose agent stopped by itself, or whose resume failed, waits for the person. A session Qoqpit numbered at its start is named once from its first exchange, with at most three words in the conversation's language, by one short question to its harness's smallest model under its own login (a session on another model source keeps its numbered name, since that source's secrets reach only the agent's launch), while the setting `kernel.sessions.autoName` is on (on by default; Claude Code only for now); `namedBy` says whether the `person`, `qoqpit` or the `conversation` named it, the page marks a name from the conversation in its tooltip, and a name the person gave is never replaced. The page offers Resume in the session's row and chat, and Resume all for a place with several interrupted sessions. Ending stops the agent and keeps the record until it is removed.

Each session's token use is counted from what its harness reports: fresh input, cache writes, cache reads and output, by model, with the time of the newest reply. A reply is counted once by its id, however often the harness reports it, and the figures are kept in `usage/` of the data directory, so they survive a restart and a reply made meanwhile is added once. `kernel.usage.get` gives one session's figures and `kernel.usage.list` every session's; a change is published on `kernel.usage.changed`, at most once a second per session. The cost is an estimate at list prices: the tokens of each kind times the model's price for that kind. Prices come from the person's setting `kernel.prices` (JSON, US dollars per million tokens), else from the table shipped in `src/qoqpit/kernel/prices.json`, which names its source and the date it was taken; `kernel.prices.get` shows a model's price and where it comes from. A model without a price has a cost of null, never zero: the session's cost then covers only its priced models and `unpriced` names the others.

The person orders the sessions and plain terminals in the list and puts them into named groups, which fold. `kernel.sessionGroups.list` gives every session and plain terminal once in that order, in no group or in its group; `kernel.sessionGroups.create`, `change` (a name, or folding), `move` (a group), `dissolve` (its sessions stay in its place) and `place` (a session into a group, out of it, or before another session or group) change them, kept in `session-groups.json` and published on `kernel.sessionGroups.changed`, so that every open page shows the same and an agent can put its session into a group. A new session or plain terminal comes at the end, or at the end of the `group` `kernel.sessions.create` or `kernel.plainTerminals.start` names; an ended session keeps its place, and a removed one or an ended plain terminal leaves it.

A session's conversation is read with `kernel.sessions.chat`: the latest events up to a `limit`, or those `before` an event, and the messages the agent has yet to take. Each event is a `message`, a `tool` call with its `result` once it returns, or a `notice` of the kernel's, with a stable `id`, a time and its `sender`: the `person`, the session's own `agent`, another `session`'s agent, or the `kernel`. `kernel.sessions.send` gives the agent a message, from the person or, with `fromSession`, from another session's agent, and returns whether it was `delivered` or `queued`; an `instruction`, such as the voice's request for a brief answer, follows the message for the agent alone, and the conversation shows the message without it; the message is shown at once as `waiting`, and once the agent takes it, it becomes the event where the agent took it (with `replaces`, its waiting id). `kernel.sessions.stop` stops the agent's turn. New events and changes to events are published on `kernel.sessions.chat.changed`. The kernel keeps the conversation, so it is read until the session is removed, after its agent ended and when its harness is gone.

`kernel.sessions.create` and `kernel.sessions.send` accept an optional client-generated `operationKey`. Retry with the same key and input after losing a result. A start key applies to the whole kernel, and a send key applies to its session. Reuse with changed input is refused. When the kernel cannot confirm an accepted outcome, it reports uncertainty with the original session id and, for a send, the original waiting event id. A retry in that state keeps the original session and input attempt. Both keys are forgotten when their session's record is removed. Use a fresh key for a deliberate new submission.

Plain terminals are a shell in a folder of a place, with no agent, kept like a session. `kernel.plainTerminals.start` takes the `place` and the `folder`, or a session to open one `beside`, in that session's place and folder, and optionally a `name`. `kernel.plainTerminals.list` lists them, `kernel.plainTerminals.rename` renames one and `kernel.plainTerminals.end` stops its shell and forgets it; each change is published as `kernel.plainTerminals.changed` or `kernel.plainTerminals.removed`. Its shell outlives the kernel while its place runs; `kernel.plainTerminals.open` starts it again, empty, in the same folder when it is gone. Messaging, usage and chats never list one. A place that runs each session in a container of its own Git worktree cannot host one.

Notes are pages an agent keeps for the person beside the chat: a plan, a list of tasks, a report with a diagram. Each is HTML of a safe subset with inline SVG; a write that holds a script, an event handler or a resource from outside the note, such as an outside image, is refused with the reason. `kernel.notes.list` gives every note, or those a `session` holds, and `kernel.notes.get` one with its content and `version`, or an earlier kept version. `kernel.notes.create`, `kernel.notes.write`, `kernel.notes.rename`, `kernel.notes.attach`, `kernel.notes.detach` and `kernel.notes.delete` change them, each published on `kernel.notes.changed` or `kernel.notes.removed`. A write names the version it is based on (`base`) and is refused, with the note left as it is, when the note has moved on. Each note is kept in `notes/` of the data directory with its last 20 versions in `note-versions/`. An agent uses the command `"$QOQPIT_MESSAGES/qoqpit-note"` (`list`, `show <id>`, `create <title>` and `write <id> --base <version>` from standard input), which acts as its session as the message command does. The page lists the chosen session's notes above the chat, opens one beside it in a frame that runs no script and loads nothing from another site, and marks what changed since the person last had it open. The person edits a note from Edit in its bar, beside the chat or on the note's own page, and starts one with New note; their save (`person` on `kernel.notes.write`) is a version like an agent's, with the person as writer, and every session that holds the note is told once in its conversation to read it again before it writes, an interrupted one once it is resumed. A note the person starts (`person` and `session` on `kernel.notes.create`) is held by that session, whose agent is told it exists. History in a note's bar lists its kept versions (`kernel.notes.versions`), newest first, shows a chosen one in place of the note with what differs from the current one marked, and restores it: `kernel.notes.restore` makes that version's content the newest version, written by the person, names the version seen as current (`base`) and is refused like a write when the note has moved on; it removes no version, though like every write it may push the oldest out of the last 20 kept, and the holders are told once. Its Notes entry lists every note in the sidebar, with a search over titles and holders' names, and opens one by itself in the main area. The person puts notes into groups, which `kernel.noteGroups.list` gives in their order, each with its notes newest change first, followed by the notes in no group; `kernel.noteGroups.create`, `change` (a name, or folding), `move`, `dissolve` and `place` (a note into a group or out of one) change them, kept in `note-groups.json` and published on `kernel.noteGroups.changed`, so that every open page shows the same.

## Plugins

Everything beyond the kernel is a plugin: a folder with a `plugin.toml`, built in under `src/qoqpit/plugins/` or the person's own under `plugins/` in the data directory. `kernel.plugins.list`, `kernel.plugins.enable` and `kernel.plugins.disable` manage them while the kernel runs. [docs/plugins.md](docs/plugins.md) shows how to write one.

Kinds of agents are specialised agents defined by instructions in a Markdown file, with no code: the plugins' and the person's own, in `agent-kinds/` of the data directory, listed by `kernel.agentKinds.list` as soon as a file is dropped there. A session keeps the instructions it started with when it is resumed (`kernel.sessions.instructions`). [docs/agent-kinds.md](docs/agent-kinds.md) shows how to write one.

## Check it

```sh
git config core.hooksPath .githooks
scripts/check
```

The first command, once per checkout, makes every push run the checks first and refuses a push that fails them. The page's tests run in Playwright's headless Chromium, which `scripts/check` downloads once into `~/.cache/ms-playwright`; on Linux it needs the libraries Chromium needs (`uv run playwright install-deps chromium` installs them, with root). `scripts/check` runs formatting, lint, strict type checks, import boundaries, dependency and size rules, and the tests; [`AGENTS.md`](AGENTS.md) lists what each enforces. While developing, `uv run qoqpit serve` runs the kernel from the checkout without installing it.

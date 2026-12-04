# Qoqpit: instructions for agents

Qoqpit is a minimal kernel for building agent-based applications. The task board is the repository's wiki. The Ona cockpit is the model for behaviour and looks: read it as a specification, copy no code from it.

## Layout

- `src/qoqpit/kernel/` is the kernel. Keep it small: what is not needed by every application belongs in a plugin. `core.py` holds the kernel's own methods.
- `src/qoqpit/kernel/api/` is the one public API: the method table (`table.py`), JSON-RPC (`rpc.py`), events (`events.py`), the OpenRPC schema and its compatibility check (`schema.py`), and HTTP with the WebSocket (`web.py`).
- `src/qoqpit/kernel/settings.py` is the settings store. A setting is described once as a `Setting` (name, type, default, label, description, scope, secret, choices) and declared with `kernel.settings.declare(owner, setting)` as `<owner>.<name>` and read with its type through `kernel.settings.value` and `watch`; a plugin does the same through `plugin.setting(setting)`, `value` and `watch`, and its declarations go when it is disabled. Clients use the `kernel.settings.*` methods; an event meant for one device (`EventHub.publish(..., device=)`) reaches only the subscribers that named it.
- `src/qoqpit/kernel/sessions.py` keeps the sessions: their records in `sessions.json`, written whole through `data.write_json` under one lock, and the open harness session of each agent that runs. They are opened only inside `Kernel.running()`, which the server's lifespan enters and which tests enter to use sessions; leaving it closes the harness sessions and leaves the agents running in their places. `session_records.py` holds what is kept and how the API shows it, `session_end.py` ends an agent and confirms it, `session_methods.py` declares `kernel.sessions.*`, and `session_sources.py` finds a session's harness, place and model source, chooses its source and model with their defaults from settings, and declares `kernel.modelSources.*`. A model source's secrets reach only the harness's launch: the record keeps the launch without them, and an error shown or kept has them replaced. A record is changed only under the lock, on its newest copy (`_update`). A session is recorded as ended only once its agent's end is confirmed: its terminal ended, or its harness's `end()` returned, on the session followed or opened again for it; otherwise the end is refused and the record kept. A session the kernel does not follow is `interrupted` only when its agent is known to have stopped (`stopped`), and `unknown` otherwise; nothing is launched into a conversation, and no terminal ended for a resume, while an agent in it may still run. A refusal in the current state is `RpcError(REFUSED, ...)` (-32004) with the `reason` in its data.
- `src/qoqpit/kernel/agent_kind_list.py` keeps every kind of agent: the plugins' and the person's own, Markdown files in `agent-kinds/` of the data directory, read again when they change and listed as failed with the reason when invalid; `agent_kind_methods.py` declares `kernel.agentKinds.*`. `session_kinds.py` keeps the instructions and reference material a session started with by their version, in `agent-kind-versions/`, so that a resume gets them after the kind changed, and hands them to the place as the launch `<session>-kind` (`LaunchRequest.kind_folder`).
- `src/qoqpit/kernel/usage.py` counts each session's token use from `HarnessSession.usage()`: per reply id, the newest figures replace the earlier ones, kept in `usage/<session>.json`; it reads the sessions `Sessions.live` holds, on opening, on a change of state and every second while working. `prices.py` is the price lookup (the person's `kernel.prices`, then the prices of the session's model source, then the shipped `prices.json`); `usage_methods.py` declares `kernel.usage.*` and `kernel.prices.get`. A cost is an estimate at list prices, and a model without a price has a cost of null, never zero.
- `src/qoqpit/kernel/chats.py` follows each session's conversation from its harness, beside its state, and gives its agent messages; `chat_records.py` holds the API's shapes and what is kept: every event as shown, appended to `chats/<session>.jsonl` (its last version counts), and the senders and waiting messages in `chats/<session>.json`; and `chat_methods.py` declares `kernel.sessions.chat|send|stop` and `kernel.sessions.chat.changed`. The kernel keeps its own copy of the conversation, so that it is read until the session is removed, with its agent ended or its harness gone, and an event the harness gives again after a restart is not published again. A message given through the API is bound to the agent's next message with the same text, the first waiting one in the order sent; who it is from is what the caller named, never read from the text. A message that matches no waiting one, after a run of messages with the same text of which one was given through the API, makes the whole run and itself `uncertain`, since a terminal does not tell who typed which. Waiting messages are gone, published once, when the agent's events end or once its end is confirmed (`Chats.ended`), and kept while an end is refused.
- `schema/openrpc-v1.json` is the committed snapshot of the API's schema; `schema/released/` holds the schema of each release as released.
- `src/qoqpit/kernel/terminals.py` reaches the places' terminals through the API: one watcher per client and terminal, within fixed byte budgets, and one typist per terminal for input in arrival order; `terminal_wire.py` holds what its methods take and give.
- `src/qoqpit/kernel/plugins.py` finds, enables and disables plugins; `kinds.py` is the mechanism behind every kind of contribution, and each kind has its contract in one module (`agent_kinds.py`, `places.py`, `harnesses.py`, `model_sources.py`).
- `src/qoqpit/plugins/` holds the built-in plugins, one folder with a `plugin.toml` each. A plugin imports only `qoqpit.plugin_api` and reaches the kernel and other plugins only through the public API.
- `src/qoqpit/testing/` holds each kind's shared contract suite and fake, for tests only.
- `docs/plugins.md` is the guide to writing a plugin, and `docs/harnesses.md` to writing a harness plugin; `tests/` builds their examples from the guides' code blocks, and runs the harness guide's example through the harness contract suite, so keep them working.
- `src/qoqpit/page/` holds the page served to the browser; see [The page](#the-page).
- `src/qoqpit/remote/` holds the code that runs on a machine other than the kernel's.
- `tests/` holds the tests; `tests/kernel.py` starts the kernel as a separate process the way a person does.
- `scripts/check` runs every check, and `.githooks/pre-push` runs it before every push. The `Check` workflow in `.github/workflows/` runs the same command on every pull request once hosted runners are available.

The kernel keeps all its data in one directory: `$QOQPIT_HOME`, else `~/.qoqpit` (`qoqpit.kernel.data.data_dir`). Nothing is written outside it. `Kernel(data)` takes it; `Kernel()` keeps everything in memory, which is what tests use unless they pass a temporary directory.

## Rules

- Typed code everywhere. The type checker's strict mode is part of the checks (`[tool.mypy]` in `pyproject.toml`); no per-line opt-outs (`# type: ignore`, `# noqa`) without a reason next to them.
- Code that must run on a machine other than the kernel's uses the standard library only, since a remote machine is assumed to have Python and nothing else. Kernel-side code may use well-maintained packages; each new one is named in its pull request with the reason.
- Asynchronous I/O in the kernel; blocking calls go off the event loop.
- Tests never touch the real data directory, the network, or real agents. A test's tmux runs on a socket in the test's temporary folder, with the test's own HOME, so the person's sessions and configuration are never reached; stop it by that socket, never by `kill-server` on another.

## The public API

The page, a phone app and every plugin use the same API, JSON-RPC 2.0 over `POST /api/v1` and the WebSocket `/api/v1/ws`; nothing has private routes, and plugins reach each other only through it.

- A method is one declaration: `@table.namespace(owner).method(name)` on `async def f(params: SomeParams) -> Result`, where the params are an `ApiModel`; add `caller: Caller` as a second parameter when it needs the connection. Routing, validation and the schema all come from it. An event topic is `namespace(owner).topic(name, Payload, summary)`, published with `kernel.events.publish`.
- Names start with the owner's namespace: `kernel.` or the plugin's id. `rpc.` is JSON-RPC's own (`rpc.discover`).
- Test a method through `Kernel.call`, without HTTP or WebSocket code of its own.
- A stream that is not an event, such as a terminal's output, is a notification declared with `namespace(owner).notification(name, Params, summary)` (`x-notifications` in the schema). It does not go through the event history; its source keeps its own messages within a budget and holds at most one place in the connection's queue (`Pending`), so a client that falls behind costs only that budget.
- After a change to the API, run `uv run qoqpit schema > schema/openrpc-v1.json` and commit it. A released method or event may be added to, never removed, renamed or changed incompatibly: `tests/test_schema.py` checks the schema against every file in `schema/released/`, whose hashes it fixes, so regenerating the snapshot cannot move a release. A release copies the snapshot into `schema/released/` and adds its hash there; a released file is never edited. A break needs a new API version.

## The page

The kernel serves `src/qoqpit/page/` at its root address as static files (`PageFiles` in `web.py`: only `.html`, `.css`, `.js` and `.svg`, under a Content-Security-Policy that keeps the page to its own files and same-origin connections). The page is a client of the public API like any other and has no routes of its own. It is plain JavaScript modules with no build step and no framework, one module per part:

- `index.html` is the layout: the sidebar and the main area, with named places (`data-slot`) where later parts and plugins put theirs: `sidebar-top`, `sessions`, `sidebar-bottom`, `main-bar`, `chat` and `note`.
- `tokens.css` holds the named tokens of the cockpit's look, rebuilt: colours of the light and the dark theme, type, spacing and shape. `page.css` draws every part with those names only; a new colour or size is a new token.
- `theme.js` applies the theme before the page is drawn: the system's, or the one chosen in this browser (`qoqpit.theme` in `localStorage`).
- `api.js` is the API client (`KernelClient`): JSON-RPC over the WebSocket, events by topic, and reconnecting by itself. After every subscription it tells its parts whether to read the current state again (`onReady`'s `reload`); otherwise the events missed were replayed from the sequence number and kernel `run` it last saw.
- `sidebar.js` lists the sessions (`kernel.sessions.*` and their events) and creates and ends them; the chosen session is kept in `localStorage` (`qoqpit.session`). `main-area.js` shows the chosen session; `app.js` puts the parts together. `icons.js` draws the icons.

Keep a part's logic in functions that know nothing of the page, above the class that draws it, so that it is tested without the DOM. `tests/test_page_logic.py` imports the modules in a browser and tests that logic and the API client against a fake WebSocket (`tests/page_support.js`); `tests/test_page.py` loads the page against a kernel served in the test's process with the fake harness and place (`tests/page.py`). Both use Playwright for Python with its Chromium, which `scripts/check` installs; no test reaches the network.

## Plugins and contracts

- Every kind of contribution has a written contract (a runtime-checkable protocol in its module), a fake, and one contract suite in `src/qoqpit/testing/` that the fake and every real implementation pass by naming themselves in a subclass. The suite knows only the contract and the public API. `uv run pytest tests/contracts` runs every suite.
- A new kind is a `Kind` in its contract module, added to `KINDS` in `plugins.py`.
- A harness is reached only through the contract in `harnesses.py`, and a place only through `places.py`. No code outside a harness plugin names a harness (`tests/test_harnesses.py` searches `src/qoqpit` for the names). The harness suite drives a harness through a driver of its own, which plays the suite's steps in the harness's source; code built on harnesses is tested with `FakeHarness`.
- A plugin's methods and topics are `<plugin id>.<name>`; `kernel` and `rpc` are reserved. Disabling a plugin withdraws everything it registered.

## Checks

In a new checkout, run `git config core.hooksPath .githooks` once: the pre-push hook then runs `scripts/check` on what is pushed and refuses the push when it fails. Run `scripts/check` before every pull request too; it needs only `uv`, and every tool is a development dependency run with `uv run --locked`. The first run downloads Playwright's headless Chromium for the page's tests into `~/.cache/ms-playwright`; later runs find it there. It enforces:

- formatting and every stable Ruff rule except those `pyproject.toml` leaves out with a reason, with ceilings of complexity 10, 50 statements, 12 branches, 6 returns and 5 arguments per function;
- strict types (mypy);
- import boundaries (import-linter, `[tool.importlinter]`): the kernel imports no plugin and nothing from the page, only tests import `qoqpit.testing`, and `qoqpit.remote` imports nothing else of Qoqpit;
- declared dependencies are the imported ones (deptry);
- `scripts/rules.py` (`[tool.qoqpit.checks]`): at most 500 lines per module; a plugin's module imports nothing of Qoqpit but `qoqpit.plugin_api` (it is loaded from its folder, so import-linter does not see it); `src/qoqpit/remote/` imports the standard library only; a `# noqa`, `# type: ignore` or `# pragma: no cover` names its rule and gives a reason on the same line (`# noqa: BLE001 - why`), and an unused one fails in Ruff or mypy;
- the tests, with branch coverage of at least 96% (`fail_under`); raise the floor when coverage grows, never lower it.

Fix the code rather than suppress a rule; suppress only where the rule is wrong for that line. Look up the current documentation of every tool and package before using it.

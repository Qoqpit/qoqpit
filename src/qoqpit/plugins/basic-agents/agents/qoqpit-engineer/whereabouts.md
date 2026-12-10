# Where the running Qoqpit is

## Reaching its API

The API is JSON-RPC 2.0 over `POST <address>`, the address ending in `/api/v1`. In a
Qoqpit session on the kernel's own computer, the session's identity file names it. Read
only that field: the same file holds the session's key, a secret.

```sh
API=$(python3 -c 'import json, os; print(json.load(open(os.path.join(os.environ["QOQPIT_MESSAGES"], "identity.json"))).get("api") or "")')
curl -s "$API" -H 'Content-Type: application/json' \
  -d '{"jsonrpc": "2.0", "id": 1, "method": "kernel.whereabouts"}'
```

When `API` is empty (a session in another place) or `QOQPIT_MESSAGES` is not set, ask the
person for the address. `rpc.discover` describes every method and event. A method's
description says what it does; when it is not plainly a reading, treat it as a change.

## What `kernel.whereabouts` gives

| Field | What it is |
|---|---|
| `version` | Qoqpit's version. |
| `pid` | The kernel's process. |
| `started` | When the kernel started. Python code changed after it is not loaded yet. |
| `python` | The Python that runs it, in the environment it was installed in. |
| `code` | The folder of the `qoqpit` package it runs. The page is served from `code/page` as the files are on disk now. |
| `repository` | The Git checkout holding `code`; null for an installed package. `git -C <repository> log -1` and `status` tell what is on disk. |
| `data` | Its data folder; null for a kernel that keeps everything in memory. |
| `log` | The file its log, standard error, is written to; null when it goes to a terminal, a pipe or a service's journal: ask the person where they started it. |
| `api` | Its API address. |

## The data folder

Read it; never write in it while the kernel runs. It holds:

- `sessions.json`: the sessions' records; `session-groups.json`: their groups and order.
- `chats/<session>.jsonl` and `chats/<session>.json`: each conversation, and its waiting
  messages and receipts.
- `messages.json`: the messages between agents.
- `notes/` and `note-versions/`: the notes and their earlier versions.
- `usage/`: each session's token use.
- `settings.json`: the settings; `secrets.json` holds the secret ones and `message-key`
  the key of the agents' messages: never read or print either.
- `agent-kinds/`: the person's own kinds of agents; `agent-kind-versions/`: the
  instructions each session started with.
- `plugins/`: the person's plugins; `plugin-data/<plugin>/`: each plugin's data, such as
  the local place's tmux socket in `plugin-data/local-place/`.
- `plain-terminals.json`: the plain terminals.
- `.kernel.lock`: held while a kernel uses the folder.

The repository's `AGENTS.md` names the module behind each file.

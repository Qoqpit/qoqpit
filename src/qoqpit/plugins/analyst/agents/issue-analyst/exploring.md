# Exploring a topic

Start from what the topic touches and read the sources that decide it. Prefer a primary
record (a log, the code, a transcript, GitHub) over a summary of it, including a report
the person gives you.

## The repository

Work in a checkout of the repository the topic is about: your session's own folder, or a
fresh clone in a scratch folder. Never another session's worktree.

- Its own rules first: `AGENTS.md`, `CLAUDE.md`, `README.md`, docs. They say what was
  already decided; an issue that contradicts them needs the person's word.
- The code and its history: `git log -p`, `git blame`, the tests, the CI workflows.
- Requirements and architecture pages the repository links: read only. Say when the topic
  changes what they describe.
- Earlier work: `gh issue list --search`, `gh pr list --search --state all`. Extend an
  open issue that covers the topic; a closed one says what was tried.

## Qoqpit

Qoqpit knows the other sessions and their conversations. Its API is JSON-RPC 2.0 over
`POST`. A session on Qoqpit's own computer finds the address in its identity file. Read
only that field: the same file holds the session's key, a secret.

```sh
API=$(python3 -c 'import json, os; print(json.load(open(os.path.join(os.environ["QOQPIT_MESSAGES"], "identity.json"))).get("api") or "")')
call() { curl -s "$API" -H 'Content-Type: application/json' -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"$1\",\"params\":$2}"; }
call kernel.sessions.list '{}'
call kernel.sessions.chat '{"id":"<session>","limit":50}'
```

Only read: a method that changes something needs the person's word. `rpc.discover`
describes every method. When the address is empty (a session in another place), ask the
person for what you need.

A file the person attached has its path in their message.

## Checking

- Count before you generalise: "24 of 26 failures are the missing label" beats "CI often
  fails".
- Separate the cause from what it set off; the plan treats the cause.
- Try a cheap check when one settles a question, never on shared state.
- Say what you did not or could not check, and why.

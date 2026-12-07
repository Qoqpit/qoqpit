# Back up Qoqpit data

Open **Settings → Backups** and enter a private Git repository. Use its absolute path on disk, an SSH address such as `git@github.com:your-account/qoqpit-backup.git`, or an HTTPS repository URL. Create the private repository and set up read and write access for the account running Qoqpit first. For SSH, set up the key or agent and establish the server's host key. For HTTPS, configure Git's credential helper for that account. Qoqpit invokes the installed Git and uses the existing login. Enter the repository URL without credentials.

Qoqpit groups changes into a copy about 30 seconds after the last write. It keeps the history on `qoqpit-backup` and uses ordinary pushes. Settings shows the time of the last successful copy, whether it includes encrypted secrets, omitted files and the most recent unresolved failure. Resolve the cause shown there and Qoqpit will retry a temporary failure. If the branch moved or belongs to a different installation, use the data folder that owns it or choose a separate repository. A file over 50 MB is omitted and reported while the rest of the copy proceeds.

## Use a passphrase

Start Qoqpit with `qoqpit serve --copy-passphrase-stdin` and enter a passphrase at the hidden prompt. For unattended startup, redirect standard input from a private file or secret provider outside the Qoqpit data directory. Supply the passphrase at each start that should copy private data. An empty input means to leave private data out. Keep the passphrase available for recovery.

The passphrase protects stored keys and each resumable session's native conversation history. The kernel applies Argon2id and AES-GCM before handing those files to Git. Settings, Qoqpit conversations, notes and versions, usage and plugin files marked for copying are also kept. The agent-message signing key is generated locally. Temporary data, local login files and unrelated harness data are excluded. Use a private repository for the whole copy.

## Restore to an empty data folder

```sh
QOQPIT_HOME=/absolute/path/to/empty-data qoqpit serve --restore-from git@github.com:your-account/qoqpit-backup.git
```

Restore runs before the server starts. An encrypted copy prompts for the passphrase in a terminal. Add `--copy-passphrase-stdin` for explicitly redirected input. An incorrect passphrase stops startup and leaves the data uninstalled. Retry with the correct passphrase. If you skip the passphrase, ordinary records are restored and private data is left out. This partial restore does not replace the source backup automatically.

A restored session is not resumed by itself. To resume a restored conversation, wait for the previous agent to stop. Make sure the place is reachable and the harness is installed. The original working folder must be available. If the session used a Git worktree, that worktree must be present at its original path.

In another terminal, list the sessions through the public JSON-RPC API. Use the port of the restored instance if it differs from `7800`.

```sh
api=http://127.0.0.1:7800/api/v1
curl -fsS -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"kernel.sessions.list"}' "$api"
```

In `result.sessions`, find the restored session by name with state `interrupted`. Copy its Qoqpit session `id` and substitute it for `QOQPIT_SESSION_ID`.

```sh
session_id='QOQPIT_SESSION_ID'
curl -fsS -H 'Content-Type: application/json' --data-binary @- "$api" <<EOF
{"jsonrpc":"2.0","id":2,"method":"kernel.sessions.resume","params":{"id":"$session_id"}}
EOF
```

Qoqpit installs the matching native history before it starts the agent. If the history is missing, the API reports why the session cannot resume. After a successful reply, select the same session in the browser sidebar and continue in its chat.

API clients can call `kernel.copies.status` for the same status shown in Settings and listen for `kernel.copies.changed` to refresh it.

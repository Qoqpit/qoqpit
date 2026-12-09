# SSH places

Add a computer with **New place** in the sidebar's Places section and choose **SSH**.
Enter a name and an address: an alias from your OpenSSH configuration, or `user@host`
with `:port` when the port is not 22. **Key file** names a private key on the kernel's
computer; leave it empty to sign in with your OpenSSH configuration and agent. The place
is available at once. **Remove place** on its page makes Qoqpit forget the computer and
leaves everything on it as it was; Qoqpit first names the sessions that would end.

The places are kept in Settings → SSH places, where each computer can also be added or
edited as a row with its name, ID, SSH alias and optional user, port, key file and
folder, and in Settings → Places with Add a place. In the API, `ssh-place.hosts` holds
them as a JSON list:

```json
[{"id": "work", "name": "Work computer", "host": "work-linux", "folder": "~/projects"}]
```

`host` is an alias in your OpenSSH configuration. `id` is a stable identifier
starting with a lowercase letter, followed by lowercase letters, digits or
hyphens. The example is available as `ssh-work` in the API. Use a new ID when
replacing a computer, so existing sessions still identify the old place. If
`folder` is omitted, the starting folder is your home directory on that
computer. For a new session, enter `.` for that folder or enter another path
on the SSH computer. Relative paths start at the configured folder. The optional
`user`, `port` and `key` are passed to OpenSSH as `-l`, `-p` and `-i` with
`IdentitiesOnly`.

After editing the list by hand, restart Qoqpit or disable and enable SSH places. The
plugin reads the list when it is enabled, and a running session keeps its place until
the kernel restarts.

An agent in this place sends messages with `qoqpit-message` and moves the person's page
with `qoqpit-page`, as on Qoqpit's own computer: both leave their requests in the session's
outbox, which Qoqpit reads through its own connection to the place. When that connection
does not answer, `qoqpit-page` says so in one line beginning `this place cannot carry
qoqpit-page`; the move is not kept for later.
Qoqpit uses your OpenSSH configuration, keys and agent to authenticate locally.
Verify and enroll the SSH server's host key with OpenSSH first. Qoqpit uses
strict host key checking and noninteractive authentication. It keeps no SSH
password, private key or separately saved host key.

The far computer needs a Linux user account with shell access, Python 3.11
or later, tmux in its PATH and the `C.UTF-8` locale. Install the harness there
before starting a session. The worker adds `~/.local/bin` to the front of its
PATH for commands and harness launches. The place reports missing prerequisites. Qoqpit
sends the launch's instructions and hooks, with separate storage and a tmux
socket under `~/.local/share/qoqpit/ssh/`. Agent messaging is local.

An endpoint model source can use the remote harness's connection to a vendor
or gateway. Qoqpit checks the source configuration and the place's ability to
pass the key privately. The harness connects to the endpoint from the SSH
computer when it runs. The model key travels through the authenticated SSH
connection, then through an owner-only Unix socket to the new harness process.
The key is never written to disk on the SSH computer.

**Carry credentials to other computers** (`kernel.carryCredentials`) is
enabled by default in General settings and controls both endpoint keys and
harness logins. Add only computers you trust with the credentials configured
for the kernel process. When a session uses the harness's own login, Qoqpit
checks the remote harness first and uses its existing login when it has one.
If the harness is signed out, Qoqpit can carry the following logins.

- Claude Code uses `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`. Anthropic
  documents this one-year subscription token for environments without a
  browser. [Claude Code authentication](https://code.claude.com/docs/en/authentication#generate-a-long-lived-token)
- GitHub Copilot uses `COPILOT_GITHUB_TOKEN` containing a personal fine-grained
  access token with the **Copilot Requests** account permission.
  [Copilot CLI authentication](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli)
- Codex uses a file-based ChatGPT login from the kernel computer. Qoqpit
  creates the SSH account's native `~/.codex/auth.json` with mode 0600 and
  checks it with `codex login status`. The file stays there as the place's
  own login, and Codex handles refresh. Codex starts through its native
  authentication path when it uses a separate `CODEX_HOME` or custom provider
  on the SSH computer. If native login is required and the configuration
  prevents the bootstrap, Qoqpit reports the reason.
  [Codex authentication](https://learn.chatgpt.com/docs/auth?surface=cli)

Set the Claude Code and Copilot tokens in the kernel process's environment.
Qoqpit sends each login over the place's connection in owner-only staging
and clears the staging file before the harness starts. Claude Code and
Copilot receive the token in the launched program's environment.
The place's existing login files and keyring entries keep their contents. If
the check cannot establish whether a place is signed in, the start reports
that condition. With carrying off, these harnesses need a login already
available on the SSH computer.

Each place opens one SSH connection on demand. Terminals, file reads and
commands share it. A disconnected session shows the reason while its tmux
session remains on the SSH computer. A watching client redraws from the current
screen when the place returns. File followers resume at their previous
positions. If a command or keystroke was in flight at disconnect, it can have
reached the remote computer and Qoqpit will not replay it.

The client uses a four-second connection deadline, retries an unavailable
place with backoff, and asks OpenSSH to detect a silent connection after
three unanswered five-second keepalives.

The SSH integration checks use Linux's `/proc`, an OpenSSH server executable,
`ssh-keygen`, and the usual OpenSSH privilege separation directory
(`/run/sshd` on Ubuntu). They start a disposable daemon on loopback with their
own host and client keys. `QOQPIT_TEST_SSHD` can name a different server
executable for the checks.

# Container sessions on Linux and macOS

Use Podman as the same unprivileged user who runs Qoqpit. Check the local engine before building:

```sh
podman --remote=false info --format '{{.Host.Security.Rootless}}'
```

The command should print `true`. Where Podman cannot run sessions, the place is shown as
**Unavailable on this computer** with the reason in its tooltip and on its page: Podman is not
installed, the computer blocks user namespaces (as inside another container, which nothing
installed there changes), Qoqpit runs as root, the image is missing or Podman does not answer.
**Hide from sidebar** in its menu keeps it out of the sidebar until that reason changes.

Build the default image from the repository root:

```sh
podman --remote=false build -t localhost/qoqpit-session:latest -f Containerfile .
```

The image includes Python, tmux, Git, Claude Code, Codex and GitHub Copilot CLI. It starts as a non-root user. The session maps that user to your UID and GID on the host. A custom image needs Python 3.11 or later, tmux, Git, `sleep`, a writable home for UID 1000 and the harness you choose. Qoqpit uses a locally installed image.

In **New session**, pick **Container on this computer** and enter a folder. In a Git repository
the session gets a separate worktree. Any other folder is worked in as it is: the container gets
that folder, readable and writable, and nothing else of the computer's disk. A folder that holds
your home folder or Qoqpit's data folder, or lies in the data folder, is refused. The files the
agent writes there are real files on the computer: if it makes a Git repository or an agent
settings folder in it, whoever later works in that folder outside the container runs under what
it says. Choose **This computer** to use an ordinary local folder or worktree. The container
place's **Container image** setting chooses its image from those installed in
Podman.
The general **Carry credentials to other computers** setting also applies to the container.

A container reaches the internet, but not this computer: under every address the computer has
for it, its network leads nowhere. So no program on the computer answers from inside, Qoqpit's
own API and a local model server among them. A session's commands, such as the message command,
work all the same: the kernel reads what they leave in the container. A container that can
still reach the computer, one made before this or before the computer got a new address, is
moved to a closed network when Qoqpit next takes it up; what runs in it keeps running.

To use another image beside the default one, add a place with **New place** in the sidebar's
Places section, choose **Container**, and enter a name and an installed image. Qoqpit keeps it
in the `container-place.places` setting, which Settings does not show, and lists it as a place
of its own. **Remove place** on its page makes Qoqpit forget it after naming the sessions that
would end; the image stays installed. The default container place cannot be removed.

The container and its terminal stay up when Qoqpit restarts. Ending the session removes its
container and network. Git worktree cleanup follows the same rules as local sessions.

To attach from your own terminal, use the session's Podman container ID and Qoqpit terminal name:

```sh
podman --remote=false exec -it -- "$container_id" sh -c '
    cd "$HOME/.local/share/qoqpit/ssh/container" &&
    exec tmux -u -S tmux.sock attach-session -t "=$1"
' sh "$terminal_name"
```

Detach with the normal tmux keys, `Ctrl+B` then `D`.

## On macOS

On a Mac, Podman runs its containers in a Linux virtual machine, `podman machine`, and the
`podman` program is only its client. Qoqpit then calls `podman` without the local engine's
options (`--remote=false`, `--default-mounts-file`, `--env-host`, `network rm --ignore`), which
that client refuses; the containers, their isolation and their mounts are the same. The
machine shares your home folder at the same path, and its user has your UID, so the files a
session writes are yours. Keep worktrees and session folders under your home folder.

Homebrew builds Podman only for Apple silicon. On an Intel Mac, take the signed
`podman-installer-macos-amd64.pkg` of the latest 5.8 release from
<https://github.com/containers/podman/releases>; the 6 releases have no Intel build. Install
it, or without an administrator expand it into your home folder and put its `podman` on your
`PATH`:

```sh
pkgutil --expand-full podman-installer-macos-amd64.pkg podman-pkg
cp -R podman-pkg/podman.pkg/Payload/podman ~/.local/opt/podman
ln -s ~/.local/opt/podman/bin/podman ~/.local/bin/podman
```

Then make and start the machine, and build the image in it from the repository root:

```sh
podman machine init
podman machine start
podman build -t localhost/qoqpit-session:latest -f Containerfile .
```

While the machine is stopped, the place is **Unavailable on this computer** and says to start
it. The machine does not start by itself when you log in.
Sessions that were in it when the kernel started show "the place cannot be reached"; once the
machine runs, the kernel looks for their agents again within a minute and follows those that still
run, without launching any.

To attach from your own terminal, run the command above without `--remote=false`.

## Git in the session worktree

The container runtime mounts the session worktree at its existing path. It covers the host's
`.git` pointer with a read-only pointer to a private Git directory. The private directory and
the session's outgoing bundle directory are writable. Git's hooks and the host's receipts are
mounted read-only. The main repository's working files and its Git metadata stay on the host.

After an ordinary Git commit on the session branch, the hook waits for the host to confirm the
update. The host checks the commit and advances the session branch while preserving staged
changes and working files. If Git cannot advance the branch without a conflict, the hook writes
both Git refs and full commit IDs to the terminal and the session's chat. The agent's commit is readable on the host
at the recovery ref shown there. If the bridge is temporarily unavailable, Git keeps the session
commit and the hook reports that it could not confirm the update.

## Real rootless Podman tests

After building the image, run:

```sh
QOQPIT_TEST_REAL_PODMAN=1 uv run --locked pytest -q -rs tests/test_container_real.py
```

Pytest uses a temporary home. If your rootless image store is under your home, use a test-only
Podman wrapper with the same explicit `--root` and `--runroot` for the image build and the tests.
On macOS, name the machine's connection, which `podman system connection list` shows, since
the temporary home has none: set `CONTAINER_HOST` to its URI and `CONTAINER_SSHKEY` to its
identity. The other tests take every Podman stand-in as the local engine's
(`QOQPIT_PODMAN_MACHINE=0`); a test of the machine's client sets it to 1.

The runtime test checks privileges, file ownership, isolation of a sibling path and cleanup.
The Git test makes two successive commits, reads the full commit ID and content on the host
after each commit, and runs another command in the same live container after each host read.

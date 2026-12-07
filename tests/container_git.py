"""Disposable host and guest checkouts for container Git tests."""

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from qoqpit.kernel.container_git import ContainerGit
from qoqpit.kernel.container_git_commands import git, value
from qoqpit.kernel.worktrees import Worktree

BRANCH = "session/container"
ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


@dataclass(frozen=True)
class Checkout:
    repo: Path
    folder: Path
    sync: ContainerGit

    @classmethod
    def create(cls, root: Path) -> Self:
        repo, folder = root / "repo", root / "linked"
        run(root, "init", "--template=", "-qb", "main", str(repo))
        for name in ("agent", "staged", "unstaged"):
            (repo / name).write_text("baseline")
        run(repo, "add", ".")
        run(repo, "commit", "-qm", "base")
        base = run(repo, "rev-parse", "HEAD")
        run(repo, "worktree", "add", "-qb", BRANCH, str(folder))
        worktree = Worktree(path=str(folder), repository=str(repo), base=base, branch=BRANCH)
        return cls(repo, folder, ContainerGit(root / "private", worktree))

    def host_changes(self) -> None:
        (self.folder / "staged").write_text("staged by host")
        run(self.folder, "add", "staged")
        (self.folder / "unstaged").write_text("unstaged by host")
        (self.folder / "untracked").write_text("untracked by host")
        (self.repo / "staged").write_text("staged in primary checkout")
        run(self.repo, "add", "staged")

    def guest(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = (
            os.environ
            | ENV
            | {
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_DIR": str(self.sync.state / "git"),
                "GIT_WORK_TREE": str(self.folder),
            }
        )
        executable = shutil.which("git")
        assert executable is not None
        return subprocess.run(
            [executable, "-c", f"core.hooksPath={self.sync.receipts / 'hooks'}", *args],
            text=True,
            env=env,
            capture_output=True,
            check=True,
            timeout=10,
        )

    def host_tip(self) -> str:
        return run(self.repo, "rev-parse", self.sync.worktree.ref)


def run(folder: Path, *args: str) -> str:
    return value(git(folder, *args, extra=ENV), f"test Git failed: {args}")


def prepared_checkout(tmp_path: Path) -> Checkout:
    checkout = Checkout.create(tmp_path)
    checkout.sync.prepare()
    return checkout


def pending_agent_commit(checkout: Checkout, text: str) -> str:
    (checkout.folder / "agent").write_text(text)
    checkout.guest("add", "--", "agent")
    checkout.guest("-c", "core.hooksPath=/dev/null", "commit", "-qm", text)
    return checkout.guest("rev-parse", "HEAD").stdout.strip()


def outgoing_bundle(checkout: Checkout, tip: str) -> Path:
    tree = checkout.sync.worktree
    entry = checkout.sync.outbox / f"{tip}.bundle"
    checkout.guest("bundle", "create", str(entry), f"{tree.base}..{tree.ref}")
    return entry

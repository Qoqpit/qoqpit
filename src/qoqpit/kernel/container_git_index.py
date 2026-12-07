"""Advance a session ref while preserving the host worktree and its staged changes."""

import hashlib
import os
import re
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from qoqpit.kernel.container_git_commands import git, value
from qoqpit.kernel.data import read_object, sync_directory, write_json
from qoqpit.kernel.places import PlaceError
from qoqpit.kernel.worktrees import Worktree

OBJECT_ID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


class IndexBusyError(Exception):
    """The host is writing the index. Leave the request pending for retry."""


@dataclass(frozen=True)
class GitUpdate:
    state: Literal["published", "conflict"]
    host_ref: str
    host_sha: str
    session_ref: str
    session_sha: str
    reason: str | None = None

    def message(self) -> str:
        if self.reason is None:
            return ""
        return (
            f"{self.reason}\n"
            f"Host: {self.host_ref} ({self.host_sha})\n"
            f"Session: {self.session_ref} ({self.session_sha})"
        )

    def receipt(self) -> dict[str, str]:
        return {"state": self.state, "message": self.message()}


@dataclass(frozen=True)
class HostIndex:
    worktree: Path
    index: Path
    ref: str

    @classmethod
    def open(cls, worktree: Worktree) -> "HostIndex":
        reason = "The host checkout is no longer the container session's linked worktree."
        folder, repo = Path(worktree.path), Path(worktree.repository)
        root = value(git(folder, "rev-parse", "--show-toplevel"), reason)
        admin = value(git(folder, "rev-parse", "--absolute-git-dir"), reason)
        common_args = ("rev-parse", "--path-format=absolute", "--git-common-dir")
        common = value(git(folder, *common_args), reason)
        if (
            Path(root) != folder
            or admin == common
            or value(git(repo, *common_args), reason) != common
        ):
            raise PlaceError(reason)
        index = Path(admin) / "index"
        return cls(folder, index, worktree.ref)

    def branch(self) -> str:
        return value(
            git(self.worktree, "rev-parse", "--verify", self.ref + "^{commit}"),
            "The host checkout has lost the session branch.",
        )

    def update(self, tip: str, recovery: str, journal: Path) -> dict[str, str]:
        if OBJECT_ID.fullmatch(tip) is None:
            raise ValueError("Invalid session commit ID")
        with index_lock(self.index, tip, journal) as token:
            saved = read_object(journal).get("receipt")
            if not isinstance(saved, dict):
                saved = self._update(tip, recovery, journal, token).receipt()
                # Retain the decision and the owned index token until the receipt is durable.
                write_json(journal, {"receipt": saved, "index": str(self.index)})
            sync_directory(journal.parent)
            return saved

    def _update(self, tip: str, recovery: str, journal: Path, token: Path) -> GitUpdate:
        if journal.exists():
            return self.finish(tip, recovery, journal, token)
        current = self.branch()
        if self.contains(current, tip):
            return GitUpdate("published", self.ref, current, self.ref, tip)
        if not self.checked_out():
            return self.conflict(current, tip, recovery, "The host checkout changed branches.")
        if not self.contains(tip, current):
            return self.conflict(current, tip, recovery, "The session and host commits diverged.")
        proposed = token.with_suffix(".next")
        try:
            shutil.copyfile(self.index, proposed)
            planned = git(
                self.worktree,
                "-c",
                "core.splitIndex=false",
                "read-tree",
                "-i",
                "-m",
                current,
                tip,
                index=proposed,
            )
            if planned.returncode:
                return self.conflict(
                    current, tip, recovery, "The host's staged changes overlap the session commit."
                )
            with token.open("wb") as target, proposed.open("rb") as source:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
            write_json(
                journal, {"base": current, "before": digest(self.index), "after": digest(token)}
            )
            sync_directory(journal.parent)
            sync_directory(self.index.parent)
        finally:
            proposed.unlink(missing_ok=True)
        return self.finish(tip, recovery, journal, token)

    def checked_out(self) -> bool:
        branch = git(self.worktree, "symbolic-ref", "--quiet", "HEAD")
        return branch.returncode == 0 and os.fsdecode(branch.stdout).rstrip("\n") == self.ref

    def finish(self, tip: str, recovery: str, journal: Path, token: Path) -> GitUpdate:
        current = self.branch()
        intent = read_object(journal)
        before, after = intent["before"], intent["after"]
        index = digest(self.index)
        if index == before and digest(token) == after and self.checked_out():
            if current == intent["base"]:
                git(self.worktree, "update-ref", "--no-deref", self.ref, tip, current)
                current = self.branch()
                if current == intent["base"]:
                    raise IndexBusyError
            if current == tip:
                self.index.with_suffix(".lock").replace(self.index)
                index = after
        if current == tip and index == after:
            sync_directory(self.index.parent)
            return GitUpdate("published", self.ref, tip, self.ref, tip)
        return self.conflict(
            current, tip, recovery, "The host checkout changed while saving the session commit."
        )

    def contains(self, tip: str, previous: str) -> bool:
        result = git(self.worktree, "merge-base", "--is-ancestor", previous, tip)
        if result.returncode not in (0, 1):
            raise PlaceError("Git could not compare the host and session commits.")
        return result.returncode == 0

    def conflict(self, host: str, session: str, recovery: str, reason: str) -> GitUpdate:
        return GitUpdate("conflict", self.ref, host, recovery, session, reason)


@contextmanager
def index_lock(index: Path, tip: str, journal: Path) -> Iterator[Path]:
    lock = index.with_suffix(".lock")
    token = index.with_suffix(f".qoqpit-{tip}")
    try:
        mode = stat.S_IMODE(index.stat().st_mode)
        fd = os.open(token, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    try:
        lock.hardlink_to(token)
    except FileExistsError as error:
        if not lock.exists() or not lock.samefile(token):
            if not journal.exists():
                token.unlink(missing_ok=True)
            raise IndexBusyError from error
    try:
        yield token
    finally:
        release_owned_lock(lock, token)
        if not journal.exists():
            token.unlink(missing_ok=True)


def clear_index_token(index: Path, tip: str) -> None:
    token = index.with_suffix(f".qoqpit-{tip}")
    release_owned_lock(index.with_suffix(".lock"), token)
    token.unlink(missing_ok=True)
    with suppress(FileNotFoundError):
        sync_directory(index.parent)


def release_owned_lock(lock: Path, token: Path) -> None:
    with suppress(FileNotFoundError):
        if lock.samefile(token):
            lock.unlink()


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()

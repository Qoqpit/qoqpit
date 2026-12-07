"""Keep a session Git directory separate and synchronise commits to its host branch."""

import os
import shutil
import stat
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile

import anyio

from qoqpit.kernel.container_git_commands import git, value
from qoqpit.kernel.container_git_index import (
    OBJECT_ID,
    HostIndex,
    IndexBusyError,
    clear_index_token,
)
from qoqpit.kernel.container_mounts import Bind
from qoqpit.kernel.data import read_object, sync_directory, write_json
from qoqpit.kernel.places import PlaceError
from qoqpit.kernel.worktrees import Worktree

GUEST_ROOT = PurePosixPath("/run/qoqpit-git")
POLL_TIME = 0.1
MAX_BUNDLE_BYTES = 256 * 1024 * 1024
GitNotice = Callable[[str, str], Awaitable[None]]


@dataclass(frozen=True)
class ContainerGit:
    state: Path
    worktree: Worktree

    @property
    def outbox(self) -> Path:
        return self.state / "outbox"

    @property
    def receipts(self) -> Path:
        return self.state / "receipts"

    def mounts(self) -> list[Bind]:
        folder = Path(self.worktree.path)
        return [
            Bind(folder, folder),
            Bind(self.state / "gitfile", folder / ".git", readonly=True),
            Bind(self.state / "git", GUEST_ROOT / "git"),
            Bind(self.outbox, GUEST_ROOT / "outbox"),
            Bind(self.receipts, GUEST_ROOT / "receipts", readonly=True),
        ]

    def prepare(self) -> None:
        """Create the private Git checkout before creating the container."""
        marker = self.state / "checkout.json"
        record = self.worktree.model_dump(mode="json")
        if self.state.is_dir():
            if read_object(marker) == record:
                return
            raise PlaceError("The session's private Git checkout is incomplete.")
        folder, repo = Path(self.worktree.path), Path(self.worktree.repository)
        host = HostIndex.open(self.worktree)
        if host.branch() != self.worktree.base or not host.checked_out():
            raise PlaceError("The host linked worktree changed before the container was created.")
        common = "--show-object-format"
        object_format = value(
            git(repo, "rev-parse", common), "Git could not read the repository format."
        )
        self.state.mkdir(mode=0o700)
        try:
            self.outbox.mkdir(mode=0o700)
            self.receipts.mkdir(mode=0o700)
            private = self.state / "git"
            value(
                git(
                    self.state,
                    "init",
                    "--template=",
                    "--bare",
                    f"--object-format={object_format}",
                    str(private),
                ),
                "Git could not create the container session's private repository.",
            )
            self.seed(private, repo, folder)
            (self.state / "gitfile").write_text(f"gitdir: {GUEST_ROOT / 'git'}\n")
            hooks = self.receipts / "hooks"
            hooks.mkdir(mode=0o700)
            hook = hooks / "post-commit"
            hook.write_bytes(files("qoqpit.remote").joinpath("container_git_hook.py").read_bytes())
            hook.chmod(0o700)
            write_json(marker, record)
            sync_directory(self.state)
        except (OSError, PlaceError):
            shutil.rmtree(self.state)
            raise

    def seed(self, private: Path, repo: Path, folder: Path) -> None:
        ref = self.worktree.ref
        reason = "Git could not initialise the session checkout."
        args = (
            (
                "fetch",
                "--no-tags",
                "--no-write-fetch-head",
                "--no-recurse-submodules",
                str(repo),
                f"{ref}:{ref}",
            ),
            ("symbolic-ref", "HEAD", ref),
            ("config", "core.bare", "false"),
            ("config", "core.hooksPath", str(GUEST_ROOT / "receipts" / "hooks")),
            ("config", "qoqpit.bundleBase", self.worktree.base),
        )
        for command in args:
            value(git(private, *command, extra={"GIT_DIR": str(private)}), reason)
        value(
            git(
                folder,
                f"--git-dir={private}",
                f"--work-tree={folder}",
                "read-tree",
                self.worktree.base,
            ),
            reason,
        )

    async def watch(self, notice: GitNotice | None = None) -> None:
        reported: set[str] = set()
        while True:
            await anyio.to_thread.run_sync(self.drain)
            if notice is not None:
                await self.report_notices(notice, reported)
            await anyio.sleep(POLL_TIME)

    async def report_notices(self, notice: GitNotice, reported: set[str]) -> None:
        pending = await anyio.to_thread.run_sync(self.notices, reported)
        for tip, message in pending:
            try:
                await notice(tip, message)
            except OSError:
                continue
            reported.add(tip)

    def notices(self, reported: set[str]) -> list[tuple[str, str]]:
        pending = []
        for path in self.receipts.glob("*.json"):
            tip = path.stem
            if tip in reported:
                continue
            receipt = read_object(path)
            message = receipt.get("message")
            if receipt.get("state") in ("conflict", "error") and isinstance(message, str):
                pending.append((tip, message))
            else:
                reported.add(tip)
        return pending

    def drain(self) -> None:
        for entry in self.outbox.iterdir():
            tip = entry.stem
            if entry.suffix == ".bundle" and OBJECT_ID.fullmatch(tip):
                self.receive(entry, tip)

    def receive(self, entry: Path, tip: str) -> None:
        receipt = self.receipts / f"{tip}.json"
        journal = self.state / f"{tip}.json"
        recovery = f"refs/qoqpit/recovered/{self.worktree.branch}/{tip}"
        try:
            if receipt.is_file():
                result = read_object(receipt)
            else:
                result = self.collect(entry, tip, recovery, journal)
                write_json(receipt, result)
            if result.get("state") != "error":
                self.complete_delivery(
                    entry, tip, recovery, published=result.get("state") == "published"
                )
        except (IndexBusyError, OSError, PlaceError):
            return

    def collect(self, entry: Path, tip: str, recovery: str, journal: Path) -> dict[str, str]:
        saved = read_object(journal).get("receipt")
        if isinstance(saved, dict):
            sync_directory(self.state)
            return saved
        repo = Path(self.worktree.repository)
        try:
            with self.snapshot(entry) as bundle:
                self.import_commit(repo, bundle, self.worktree.ref, tip, recovery)
            return HostIndex.open(self.worktree).update(tip, recovery, journal)
        except PlaceError as error:
            return {"state": "error", "message": str(error)}

    def complete_delivery(self, entry: Path, tip: str, recovery: str, *, published: bool) -> None:
        journal = self.state / f"{tip}.json"
        saved = read_object(journal)
        if saved:
            sync_directory(self.receipts)
            if "index" in saved:
                clear_index_token(Path(saved["index"]), tip)
            if published and not self.remove_recovery_ref(recovery, tip):
                return
            journal.unlink(missing_ok=True)
            sync_directory(self.state)
        entry.unlink(missing_ok=True)

    def remove_recovery_ref(self, recovery: str, tip: str) -> bool:
        repo = Path(self.worktree.repository)
        removed = git(repo, "update-ref", "--no-deref", "-d", recovery, tip)
        if removed.returncode == 0:
            return True
        # A failed delete also occurs if the ref has already gone or now points elsewhere.
        refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)", recovery)
        expected = os.fsencode(f"{recovery} {tip}")
        return refs.returncode == 0 and expected not in refs.stdout.splitlines()

    @contextmanager
    def snapshot(self, entry: Path) -> Iterator[Path]:
        """Pass Git a regular, bounded snapshot instead of an agent-controlled path."""
        fd = os.open(entry, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source, NamedTemporaryFile(dir=self.state) as snapshot:
            mode = os.fstat(source.fileno())
            if not stat.S_ISREG(mode.st_mode) or mode.st_size > MAX_BUNDLE_BYTES:
                raise PlaceError("The session commit bundle exceeds the safe import limits.")
            remaining = MAX_BUNDLE_BYTES
            while chunk := source.read(min(remaining + 1, 1024 * 1024)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise PlaceError("The session commit bundle exceeds the safe import limits.")
                snapshot.write(chunk)
            snapshot.flush()
            yield Path(snapshot.name)

    @staticmethod
    def import_commit(repo: Path, bundle: Path, ref: str, tip: str, recovery: str) -> None:
        reason = "Git could not verify the session commit bundle."
        heads = value(git(repo, "bundle", "list-heads", str(bundle)), reason)
        if heads != f"{tip} {ref}":
            raise PlaceError(reason)
        value(git(repo, "bundle", "verify", "--quiet", str(bundle)), reason)
        value(
            git(
                repo,
                "-c",
                "fetch.fsckObjects=true",
                "fetch",
                "--no-tags",
                "--no-write-fetch-head",
                "--no-recurse-submodules",
                "--no-auto-maintenance",
                str(bundle),
                f"{ref}:{recovery}",
            ),
            reason,
        )
        actual = value(git(repo, "rev-parse", "--verify", recovery + "^{commit}"), reason)
        if actual != tip:
            raise PlaceError(reason)

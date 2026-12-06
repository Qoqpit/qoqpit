"""Failures at the backup boundaries preserve the last copy and the local work."""

import json
import os
import shlex
import shutil
import signal
from collections.abc import Sequence
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.copy_restore import RESTORE, STAGING
from qoqpit.kernel.places import CommandResult, PlaceUnreachableError
from qoqpit.testing.fake_harness import FakeHarness
from tests import test_copy_restore
from tests.copy_support import BACKUP, git, repository
from tests.kernel import StartKernel
from tests.native_memory import KEPT, REMEMBER
from tests.sessions import listed
from tests.sessions import running as running_fake
from tests.ssh_place import script
from tests.test_copy_restore import Kept, _assert_read, _launcher, _read_history
from tests.test_native_backup import (
    FIXTURE,
    NativeRun,
    _ask,
    _call,
    _record,
    _resume_and_recall,
    _save,
    _serve,
)
from tests.test_session_worktrees import GitPlace, sample_repo
from tests.test_session_worktrees import git as worktree_git

kept = test_copy_restore.kept

THEME = {"key": "kernel.theme"}
NEXT = "refs/heads/another-writer"


async def stage_another_writers_copy(folder: Path, remote: Path) -> str:
    branch = BACKUP.removeprefix("refs/heads/")
    await git(folder, "clone", "--branch", branch, str(remote), "writer")
    writer = folder / "writer"
    original = json.loads((writer / "data/settings.json").read_bytes())
    original["shared"]["kernel.theme"] = "light"
    (writer / "data/settings.json").write_text(json.dumps(original))
    await git(
        writer,
        "-c",
        "user.name=Other test writer",
        "-c",
        "user.email=other@example.invalid",
        "commit",
        "-am",
        "Keep later settings",
    )
    await git(writer, "push", str(remote), f"HEAD:{NEXT}")
    return (await git(writer, "rev-parse", "HEAD")).stdout.decode().strip()


def deny_fetch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backup: Kept,
    newer: str | None,
) -> Path:
    git_path = shutil.which("git")
    assert git_path is not None
    programs = tmp_path / "transport"
    programs.mkdir()
    denied = programs / "deny-fetch"
    denied.touch()
    advance = (
        "true"
        if newer is None
        else shlex.join(
            [git_path, "-C", str(backup.remote), "update-ref", BACKUP, newer, backup.history[0]]
        )
    )
    script(
        programs / "git",
        f"""if [ "${{1:-}}" = fetch ] && [ -f {shlex.quote(str(denied))} ]; then
    {advance} || exit 99
    exit 128
fi
exec {shlex.quote(git_path)} "$@"
""",
    )
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    return denied


@pytest.mark.parametrize("concurrent_writer", [False, True])
def test_restore_explains_a_fetch_refusal_and_can_then_read_the_current_copy(
    tmp_path: Path,
    start_kernel: StartKernel,
    monkeypatch: pytest.MonkeyPatch,
    kept: Kept,
    *,
    concurrent_writer: bool,
) -> None:
    newer = (
        anyio.run(stage_another_writers_copy, tmp_path, kept.remote) if concurrent_writer else None
    )
    blocked = deny_fetch(tmp_path, monkeypatch, kept, newer)
    expected_history = [newer, *kept.history] if newer else kept.history
    theme = "light" if newer else "dark"

    failed = start_kernel("--restore-from", str(kept.remote), wait=False)
    assert failed.process.wait(timeout=10) == 1
    reason = "the Git backup branch moved" if newer else "check the repository's read access"
    assert reason in failed.log.read_text()
    assert not (failed.data / "settings.json").exists()
    assert _read_history(kept.remote) == expected_history
    remote_settings = anyio.run(git, kept.remote, "show", f"{BACKUP}:data/settings.json").stdout
    assert json.loads(remote_settings)["shared"]["kernel.theme"] == theme

    blocked.unlink()
    restored = start_kernel()
    assert restored.call("kernel.settings.get", THEME)["result"]["value"] == theme
    note = restored.call("kernel.notes.get", {"id": kept.note})["result"]
    assert note["content"] == "<p>Second</p>"
    assert restored.stop() == 0
    assert _read_history(kept.remote) == expected_history


def test_a_harness_without_native_import_cannot_launch_a_restored_conversation(
    tmp_path: Path,
) -> None:
    remote = anyio.run(repository, tmp_path)
    with _serve(tmp_path / "source") as source:
        session = _call(source, "sessions.create", place=FIXTURE, harness=FIXTURE, folder=".")
        _ask(source, session["id"], REMEMBER, KEPT)
        marker = _record(source.home, session["conversation"])["marker"]
        ended = _call(source, "sessions.create", place=FIXTURE, harness=FIXTURE, folder=".")
        _ask(source, ended["id"], REMEMBER, KEPT)
        _call(source, "sessions.end", id=ended["id"])
        _save(source, remote, [session["id"]])
        entries = anyio.run(git, remote, "ls-tree", "-r", "--name-only", BACKUP).stdout
        assert f"native-history/{ended['id']}.json".encode() not in entries
    original = _read_history(remote)

    with _serve(tmp_path / "limited", remote, run=NativeRun(native_history=False)) as restored:
        refused = restored.call("kernel.sessions.resume", {"id": session["id"]})["error"]
        assert "this harness cannot restore the native history" in refused["data"]["reason"]
        current = _call(restored, "sessions.get", id=session["id"])
        assert current["state"] == "interrupted"
        assert current["conversation"] == session["conversation"]
        assert not (restored.home / FIXTURE).exists()
        assert _read_history(remote) == original

    with _serve(tmp_path / "supported", remote) as restored:
        _resume_and_recall(restored, session, marker)


class WorktreeUnavailable(GitPlace):
    checkout: str | None = None

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if self.checkout is not None and folder == self.checkout:
            raise PlaceUnreachableError("test checkout is temporarily unavailable")
        return await super().run(command, time_limit, folder)


@pytest.mark.anyio
async def test_ending_a_session_keeps_work_when_the_checkout_cannot_be_verified(
    tmp_path: Path,
) -> None:
    repo = await sample_repo(tmp_path)
    place = WorktreeUnavailable(tmp_path / "worktrees")
    async with running_fake(tmp_path / "data", FakeHarness(), place) as kernel:
        session = await kernel.call(
            "kernel.sessions.create",
            {"harness": "fake", "place": "fake", "folder": str(repo), "workspace": "worktree"},
        )
        checkout = Path(session["folder"])
        edited = checkout / "sample.txt"
        edited.write_text("uncommitted work\n")
        branch = session["worktree"]["branch"]
        tip = await worktree_git(repo, "rev-parse", branch)
        place.checkout = str(checkout)
        ended = await kernel.call("kernel.sessions.end", {"id": session["id"]})
        assert ended["state"] == "ended"
        assert ended["worktree"]["removed"] is False
        assert ended["worktree"]["reason"] == "the checkout could not be verified in its place"

    assert edited.read_text() == "uncommitted work\n"
    assert await worktree_git(repo, "rev-parse", branch) == tip
    async with running_fake(tmp_path / "data", FakeHarness(), place) as kernel:
        assert (await listed(kernel))[0]["worktree"] == ended["worktree"]


def test_a_readable_copy_survives_an_unsafe_restored_archive_until_it_is_repaired(
    tmp_path: Path,
) -> None:
    original = anyio.run(repository, tmp_path)
    second = tmp_path / "second"
    second.mkdir()
    next_copy = anyio.run(repository, second)
    with _serve(tmp_path / "source") as source:
        session = _call(source, "sessions.create", place=FIXTURE, harness=FIXTURE, folder=".")
        _ask(source, session["id"], REMEMBER, KEPT)
        marker = _record(source.home, session["conversation"])["marker"]
        _save(source, original, [session["id"]])
    source_history = _read_history(original)
    entry = f"native-history/{session['id']}.json"

    with _serve(tmp_path / "middle", original) as restored:
        archive = restored.data / entry
        saved = archive.read_bytes()
        outside = tmp_path / "unrelated.json"
        outside.write_text("unrelated contents")
        archive.unlink()
        archive.symlink_to(outside)
        answer = restored.call("kernel.sessions.resume", {"id": session["id"]})["error"]
        assert "not a regular kept file" in answer["data"]["reason"]
        assert not (restored.home / FIXTURE).exists()

        _save(restored, next_copy, [])
        first = _read_history(next_copy)
        manifest = anyio.run(git, next_copy, "show", f"{BACKUP}:copy.json").stdout
        assert json.loads(manifest)["omitted"] == [entry]
        assert outside.read_text() == "unrelated contents"
        assert _read_history(original) == source_history

        archive.unlink()
        archive.write_bytes(saved)
        _call(restored, "settings.set", **THEME, value="dark")
        _save(restored, next_copy, [session["id"]])
        assert _read_history(next_copy)[1:] == first
        assert _read_history(original) == source_history

    with _serve(tmp_path / "final", next_copy) as restored:
        _resume_and_recall(restored, session, marker)


def test_restore_refuses_staged_notes_outside_the_journal_and_can_continue(
    tmp_path: Path,
    start_kernel: StartKernel,
    kept: Kept,
) -> None:
    interrupted = start_kernel(
        "--restore-from", str(kept.remote), command=_launcher("interrupt-install"), wait=False
    )
    assert interrupted.process.wait(timeout=10) == -signal.SIGKILL
    staged = interrupted.data / RESTORE / STAGING / "notes"
    outside = tmp_path / "outside-notes"
    staged.rename(outside)
    staged.symlink_to(outside, target_is_directory=True)
    titles = {path.name: path.read_bytes() for path in outside.iterdir()}

    refused = start_kernel(wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "A staged file points outside the restore journal" in refused.log.read_text()
    assert not (refused.data / "notes").exists()
    assert {path.name: path.read_bytes() for path in outside.iterdir()} == titles
    assert _read_history(kept.remote) == kept.history

    staged.unlink()
    outside.rename(staged)
    restored = start_kernel()
    _assert_read(restored, kept)
    assert restored.stop() == 0
    assert _read_history(kept.remote) == kept.history

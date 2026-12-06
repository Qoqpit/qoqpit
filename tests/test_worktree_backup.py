"""A restored conversation may resume only in its own worktree."""

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.api.table import REFUSED
from tests import copilot_stand_in
from tests.copy_support import repository
from tests.native_memory import KEPT, RECALL, REMEMBER, remembered
from tests.ssh_place import Computer, computer, force_shell
from tests.test_native_backup import (
    MEMORY,
    NativeRun,
    _ask,
    _call,
    _native_file,
    _no_plaintext,
    _save,
    _serve,
)
from tests.test_session_worktrees import git, sample_repo


@contextmanager
def copilot_computer(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    folder.mkdir()
    with monkeypatch.context() as patch, computer(folder, patch) as machine:
        copilot_stand_in.stand_in(machine.bin)
        force_shell(
            folder / "forced",
            machine.home,
            f"{machine.bin}:/usr/bin:/bin",
            f"QOQPIT_NATIVE_FIXTURE={MEMORY}",
        )
        yield machine


def edit_worktree(checkout: Path) -> tuple[bytes, str]:
    edit = uuid4().hex.encode()
    filename = f"worktree-only-{uuid4().hex}.txt"
    (checkout / "sample.txt").write_bytes(edit)
    (checkout / filename).write_bytes(edit)
    return edit, filename


@pytest.mark.parametrize("checkout_at_resume", ["missing", "foreign"])
def test_a_restored_session_waits_for_its_worktree_before_installing_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_at_resume: str
) -> None:
    repo = anyio.run(sample_repo, tmp_path)
    remote = anyio.run(repository, tmp_path)
    run = NativeRun(harness="copilot", ssh=True)
    with (
        copilot_computer(tmp_path / "source-place", monkeypatch) as original,
        _serve(tmp_path / "source-kernel", run=run) as source,
    ):
        session = _call(
            source,
            "sessions.create",
            place="ssh-test",
            folder=str(repo),
            harness="copilot",
            workspace="worktree",
        )
        _ask(source, session["id"], REMEMBER, KEPT)
        session = _call(source, "sessions.get", id=session["id"])
        native = _native_file(original.home, "copilot", session["conversation"])
        earlier = native.read_bytes()
        marker = remembered(native)
        checkout = Path(session["folder"])
        branch = session["worktree"]["branch"]
        assert anyio.run(git, checkout, "branch", "--show-current") == branch
        project_edit, loose_file = edit_worktree(checkout)
        _save(source, remote, [session["id"]])
    _no_plaintext(remote, b"original\n", project_edit, loose_file.encode(), marker.encode())

    parked = tmp_path / "parked checkout"
    checkout.rename(parked)
    if checkout_at_resume == "foreign":
        anyio.run(git, repo, "clone", "--no-local", "--branch", branch, ".", str(checkout))

    with (
        copilot_computer(tmp_path / "restored-place", monkeypatch) as fresh,
        _serve(tmp_path / "restored-kernel", remote, run=run) as restored,
    ):
        kept = _call(restored, "sessions.get", id=session["id"])
        assert (kept["folder"], kept["worktree"]) == (session["folder"], session["worktree"])
        history = fresh.home / ".copilot" / "session-state"
        assert not history.exists()
        refusal = restored.call("kernel.sessions.resume", {"id": session["id"]})["error"]
        assert refusal["code"] == REFUSED
        expected = "is missing at" if checkout_at_resume == "missing" else "no longer the session"
        assert expected in refusal["data"]["reason"]
        written_before_checkout = sorted(
            str(path.relative_to(history)) for path in history.rglob("*")
        )
        assert fresh.tmux("list-sessions", "-F", "#{session_name}") == ""
        assert _call(restored, "sessions.get", id=session["id"])["state"] == "interrupted"

        if checkout_at_resume == "foreign":
            assert (checkout / "sample.txt").read_bytes() == b"original\n"
            shutil.rmtree(checkout)
        else:
            assert not checkout.exists()
        parked.rename(checkout)

        resumed = _call(restored, "sessions.resume", id=session["id"])
        assert resumed["conversation"] == session["conversation"]
        assert (resumed["folder"], resumed["worktree"]) == (session["folder"], session["worktree"])
        assert anyio.run(git, checkout, "branch", "--show-current") == branch
        assert fresh.tmux(
            "display-message", "-t", f"={resumed['terminal']}:", "-p", "#{pane_current_path}"
        ) == str(checkout)
        assert (checkout / loose_file).read_bytes() == project_edit
        _ask(restored, session["id"], RECALL, marker)
        on_disk = _native_file(fresh.home, "copilot", session["conversation"]).read_bytes()
        assert on_disk.startswith(earlier)
        assert RECALL.encode() in on_disk[len(earlier) :]
        assert written_before_checkout == [], "refused resume wrote native history"

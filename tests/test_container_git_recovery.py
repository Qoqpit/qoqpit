"""Recover interrupted container Git updates in disposable host repositories."""

import json
import os
from contextlib import suppress
from pathlib import Path

import pytest

from qoqpit.kernel import container_git
from qoqpit.kernel.container_git_index import HostIndex
from qoqpit.kernel.data import sync_directory, write_json
from tests.container_git import (
    BRANCH,
    Checkout,
    outgoing_bundle,
    pending_agent_commit,
    prepared_checkout,
    run,
)

checkout = pytest.fixture(prepared_checkout, name="checkout")


def test_a_failed_checkout_write_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = Checkout.create(tmp_path)
    checkout.host_changes()
    host = HostIndex.open(checkout.sync.worktree)
    index = host.index.read_bytes()
    marker = checkout.sync.state / "checkout.json"

    def interrupt(path: Path, record: dict[str, object]) -> None:
        assert path == marker
        assert (checkout.sync.state / "git" / "index").is_file()
        assert (checkout.sync.receipts / "hooks" / "post-commit").is_file()
        path.mkdir()
        write_json(path, record)

    with monkeypatch.context() as storage:
        storage.setattr(container_git, "write_json", interrupt)
        with pytest.raises(IsADirectoryError):
            checkout.sync.prepare()
    assert not checkout.sync.state.exists()
    assert checkout.host_tip() == checkout.sync.worktree.base
    assert host.index.read_bytes() == index
    assert run(checkout.repo, "show", ":staged") == "staged in primary checkout"
    assert (checkout.folder / "untracked").read_text() == "untracked by host"

    restarted = container_git.ContainerGit(checkout.sync.state, checkout.sync.worktree)
    restarted.prepare()
    assert json.loads(marker.read_text()) == checkout.sync.worktree.model_dump(mode="json")
    tip = pending_agent_commit(checkout, "first commit after retry")
    assert outgoing_bundle(checkout, tip).is_file()
    restarted.drain()
    assert checkout.host_tip() == tip
    assert run(checkout.repo, "show", f"{tip}:agent") == "first commit after retry"
    assert run(checkout.folder, "show", ":staged") == "staged by host"
    assert (checkout.folder / "unstaged").read_text() == "unstaged by host"


def test_redelivering_a_confirmed_bundle_preserves_later_host_work(checkout: Checkout) -> None:
    tip = pending_agent_commit(checkout, "already published")
    entry = outgoing_bundle(checkout, tip)
    bundle = entry.read_bytes()
    checkout.sync.drain()
    receipt = checkout.sync.receipts / f"{tip}.json"
    saved = receipt.read_bytes()
    assert json.loads(saved)["state"] == "published"
    assert not entry.exists()
    assert checkout.host_tip() == tip

    (checkout.folder / "agent").write_text("later host commit")
    run(checkout.folder, "add", "agent")
    run(checkout.folder, "commit", "-qm", "later host commit")
    checkout.host_changes()
    later = checkout.host_tip()
    host = HostIndex.open(checkout.sync.worktree)
    index = host.index.read_bytes()
    refs = run(checkout.repo, "for-each-ref")
    entry.write_bytes(bundle)
    checkout.sync.drain()
    assert not entry.exists()
    assert receipt.read_bytes() == saved
    assert host.index.read_bytes() == index
    assert run(checkout.repo, "for-each-ref") == refs
    assert checkout.host_tip() == later
    assert run(checkout.repo, "show", f"{later}:agent") == "later host commit"
    assert run(checkout.repo, "show", f"{tip}:agent") == "already published"
    assert run(checkout.folder, "show", ":staged") == "staged by host"
    assert (checkout.folder / "unstaged").read_text() == "unstaged by host"


def interrupt_index_replace(checkout: Checkout, monkeypatch: pytest.MonkeyPatch) -> Path:
    host = HostIndex.open(checkout.sync.worktree)
    lock = host.index.with_suffix(".lock")
    replace = Path.replace

    def reject_lock_write(source: Path, destination: str | os.PathLike[str]) -> Path:
        if source == lock:
            assert Path(destination) == host.index
            raise PermissionError("The host index could not be replaced.")
        return replace(source, destination)

    with monkeypatch.context() as storage:
        storage.setattr(Path, "replace", reject_lock_write)
        checkout.sync.drain()
    assert not lock.exists()
    return host.index


@pytest.mark.parametrize("host_change", ["index", "branch"])
def test_recovery_keeps_host_changes_made_after_an_interrupted_save(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch, host_change: str
) -> None:
    checkout.host_changes()
    tip = pending_agent_commit(checkout, "session commit during interrupted save")
    entry = outgoing_bundle(checkout, tip)
    journal = checkout.sync.state / f"{tip}.json"
    receipt = checkout.sync.receipts / f"{tip}.json"
    index = interrupt_index_replace(checkout, monkeypatch)
    token = index.with_suffix(f".qoqpit-{tip}")
    assert checkout.host_tip() == tip
    assert journal.is_file()
    assert token.is_file()
    assert entry.is_file()
    assert not receipt.exists()

    host_ref = checkout.sync.worktree.ref
    if host_change == "index":
        (checkout.folder / "staged").write_text("new host staging")
        run(checkout.folder, "add", "staged")
    else:
        run(checkout.repo, "commit", "-qm", "new host branch tip")
        host_commit = run(checkout.repo, "rev-parse", "HEAD")
        assert host_commit != tip
        run(checkout.repo, "update-ref", host_ref, host_commit, tip)
    current = checkout.host_tip()
    saved_index = index.read_bytes()
    staged = "new host staging" if host_change == "index" else "staged by host"
    assert run(checkout.folder, "show", ":staged") == staged

    restarted = container_git.ContainerGit(checkout.sync.state, checkout.sync.worktree)
    restarted.prepare()
    restarted.drain()
    recovery = f"refs/qoqpit/recovered/{BRANCH}/{tip}"
    outcome = json.loads(receipt.read_text())
    assert outcome == {
        "state": "conflict",
        "message": "The host checkout changed while saving the session commit.\n"
        f"Host: {host_ref} ({current})\nSession: {recovery} ({tip})",
    }
    assert restarted.notices(set()) == [(tip, outcome["message"])]
    assert checkout.host_tip() == current
    assert run(checkout.repo, "rev-parse", recovery) == tip
    session_text = "session commit during interrupted save"
    assert run(checkout.repo, "show", f"{recovery}:agent") == session_text
    assert run(checkout.repo, "show", f"{host_ref}:agent") == (
        session_text if host_change == "index" else "baseline"
    )
    assert index.read_bytes() == saved_index
    assert run(checkout.folder, "show", ":staged") == staged
    assert (checkout.folder / "unstaged").read_text() == "unstaged by host"
    assert (checkout.folder / "untracked").read_text() == "untracked by host"
    assert not journal.exists()
    assert not token.exists()
    assert not index.with_suffix(".lock").exists()
    assert not entry.exists()


def test_a_conflict_survives_failure_to_write_its_receipt(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout.host_changes()
    session_text = "commit with a deferred conflict receipt"
    tip = pending_agent_commit(checkout, session_text)
    entry = outgoing_bundle(checkout, tip)
    receipt = checkout.sync.receipts / f"{tip}.json"
    journal = checkout.sync.state / f"{tip}.json"
    recovery = f"refs/qoqpit/recovered/{BRANCH}/{tip}"
    index = interrupt_index_replace(checkout, monkeypatch)
    assert checkout.host_tip() == tip
    assert journal.is_file()

    (checkout.folder / "staged").write_text("staged after the interrupted save")
    run(checkout.folder, "add", "staged")
    saved_index = index.read_bytes()
    attempted: list[dict[str, str]] = []

    def reject_receipt(path: Path, result: dict[str, str]) -> None:
        assert path == receipt
        attempted.append(result)
        raise PermissionError("The conflict receipt could not be written.")

    previous = container_git.ContainerGit(checkout.sync.state, checkout.sync.worktree)
    previous.prepare()
    with monkeypatch.context() as storage, suppress(PermissionError):
        storage.setattr(container_git, "write_json", reject_receipt)
        previous.drain()
    message = (
        "The host checkout changed while saving the session commit.\n"
        f"Host: {checkout.sync.worktree.ref} ({tip})\nSession: {recovery} ({tip})"
    )
    assert attempted == [{"state": "conflict", "message": message}]
    assert not receipt.exists()
    assert entry.is_file()
    assert run(checkout.repo, "show", f"{recovery}:agent") == session_text
    assert index.read_bytes() == saved_index

    restarted = container_git.ContainerGit(checkout.sync.state, checkout.sync.worktree)
    restarted.prepare()
    restarted.drain()
    assert json.loads(receipt.read_text()) == attempted[0]
    assert restarted.notices(set()) == [(tip, message)]
    assert checkout.host_tip() == tip
    assert run(checkout.repo, "show", f"{checkout.sync.worktree.ref}:agent") == session_text
    assert run(checkout.repo, "rev-parse", recovery) == tip
    assert run(checkout.repo, "show", f"{recovery}:agent") == session_text
    assert index.read_bytes() == saved_index
    assert run(checkout.folder, "show", ":staged") == "staged after the interrupted save"
    assert run(checkout.repo, "show", ":staged") == "staged in primary checkout"
    assert (checkout.folder / "unstaged").read_text() == "unstaged by host"
    assert (checkout.folder / "untracked").read_text() == "untracked by host"
    assert not journal.exists()
    assert not index.with_suffix(f".qoqpit-{tip}").exists()
    assert not index.with_suffix(".lock").exists()
    assert not entry.exists()


def interrupt_receipt_sync(checkout: Checkout, monkeypatch: pytest.MonkeyPatch) -> None:
    attempted: list[Path] = []

    def interrupt_sync(path: Path) -> None:
        if path == checkout.sync.receipts:
            attempted.append(path)
            raise PermissionError("The receipt directory could not be synced.")
        sync_directory(path)

    with monkeypatch.context() as storage, suppress(PermissionError):
        storage.setattr(container_git, "sync_directory", interrupt_sync)
        checkout.sync.drain()
    assert attempted == [checkout.sync.receipts]


def test_publication_cleanup_resumes_after_the_receipt_directory_cannot_be_synced(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout.host_changes()
    tip = pending_agent_commit(checkout, "published before the receipt sync")
    entry = outgoing_bundle(checkout, tip)
    receipt = checkout.sync.receipts / f"{tip}.json"
    journal = checkout.sync.state / f"{tip}.json"
    recovery = f"refs/qoqpit/recovered/{BRANCH}/{tip}"
    host = HostIndex.open(checkout.sync.worktree)
    lock = host.index.with_suffix(".lock")
    interrupt_receipt_sync(checkout, monkeypatch)
    saved = receipt.read_bytes()
    assert json.loads(saved) == {"state": "published", "message": ""}
    assert checkout.host_tip() == tip
    assert run(checkout.repo, "rev-parse", recovery) == tip
    assert entry.is_file()

    lock.write_text("external Git writer")
    staged = host.index.read_bytes()
    restarted = container_git.ContainerGit(checkout.sync.state, checkout.sync.worktree)
    restarted.prepare()
    restarted.drain()
    assert run(checkout.repo, "for-each-ref", "--format=%(refname)", recovery) == ""
    assert receipt.read_bytes() == saved
    assert checkout.host_tip() == tip
    assert run(checkout.repo, "show", f"{tip}:agent") == "published before the receipt sync"
    assert host.index.read_bytes() == staged
    assert run(checkout.folder, "show", ":staged") == "staged by host"
    assert lock.read_text() == "external Git writer"
    assert not journal.exists()
    assert not host.index.with_suffix(f".qoqpit-{tip}").exists()
    assert not entry.exists()


@pytest.mark.parametrize("after_unlock", ["unchanged", "already-removed", "replaced"])
def test_publication_cleanup_retries_after_a_foreign_recovery_ref_lock(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch, after_unlock: str
) -> None:
    checkout.host_changes()
    content = "published before retrying recovery ref cleanup"
    tip = pending_agent_commit(checkout, content)
    entry = outgoing_bundle(checkout, tip)
    receipt = checkout.sync.receipts / f"{tip}.json"
    journal = checkout.sync.state / f"{tip}.json"
    recovery = f"refs/qoqpit/recovered/{BRANCH}/{tip}"
    interrupt_receipt_sync(checkout, monkeypatch)
    saved = receipt.read_bytes()
    assert json.loads(saved) == {"state": "published", "message": ""}
    host = HostIndex.open(checkout.sync.worktree)
    index = host.index.read_bytes()
    ref = Path(run(checkout.repo, "rev-parse", "--path-format=absolute", "--git-path", recovery))
    lock = ref.with_name(f"{ref.name}.lock")
    lock.write_bytes(b"external Git writer")
    lock_state = (lock.stat().st_ino, lock.read_bytes())

    reopened = container_git.ContainerGit(checkout.sync.state, checkout.sync.worktree)
    reopened.prepare()
    reopened.drain()
    assert (lock.stat().st_ino, lock.read_bytes()) == lock_state
    assert run(checkout.repo, "rev-parse", recovery) == tip
    assert receipt.read_bytes() == saved
    pending = (journal.exists(), entry.exists())
    lock.unlink()
    if after_unlock == "already-removed":
        run(checkout.repo, "update-ref", "--no-deref", "-d", recovery, tip)
    if after_unlock == "replaced":
        run(checkout.repo, "update-ref", "--no-deref", recovery, checkout.sync.worktree.base, tip)

    restarted = container_git.ContainerGit(checkout.sync.state, checkout.sync.worktree)
    restarted.prepare()
    restarted.drain()
    actual = run(checkout.repo, "for-each-ref", "--format=%(objectname)", recovery)
    assert actual == (checkout.sync.worktree.base if after_unlock == "replaced" else "")
    assert pending == (True, True)
    assert not journal.exists()
    assert not entry.exists()
    assert receipt.read_bytes() == saved
    assert restarted.notices(set()) == []
    assert checkout.host_tip() == tip
    assert run(checkout.repo, "show", f"{tip}:agent") == content
    assert host.index.read_bytes() == index
    assert run(checkout.folder, "show", ":staged") == "staged by host"
    assert (checkout.folder / "unstaged").read_text() == "unstaged by host"
    assert (checkout.folder / "untracked").read_text() == "untracked by host"

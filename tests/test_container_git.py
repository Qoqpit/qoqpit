"""Exercise the session Git handoff with ordinary commits and disposable repositories."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel import container_git
from qoqpit.kernel.container_git_index import HostIndex, IndexBusyError
from qoqpit.kernel.places import PlaceError
from qoqpit.remote import container_git_hook
from tests.container_git import (
    BRANCH,
    Checkout,
    outgoing_bundle,
    pending_agent_commit,
    prepared_checkout,
    run,
)


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    return prepared_checkout(tmp_path)


@pytest.fixture
def measured_checkout(checkout: Checkout) -> Checkout:
    hook = checkout.sync.receipts / "hooks" / "post-commit"
    source = Path(container_git_hook.__file__).resolve()
    assert hook.read_bytes() == source.read_bytes()
    # Keep Git's installed path so the hook finds its receipts while coverage finds its source.
    hook.unlink()
    hook.symlink_to(source)
    return checkout


@pytest.mark.anyio
async def test_two_commits_are_immediately_visible_with_host_changes_preserved(
    checkout: Checkout,
) -> None:
    hook = anyio.Path(checkout.sync.receipts / "hooks" / "post-commit")
    assert await hook.is_file()
    assert not await hook.is_symlink()
    assert stat.S_IMODE((await hook.stat()).st_mode) == 0o700
    assert await hook.read_bytes() == await anyio.Path(container_git_hook.__file__).read_bytes()
    checkout.host_changes()
    staged = run(checkout.folder, "diff", "--cached", "--binary")
    primary = run(checkout.repo, "diff", "--cached", "--binary")
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(checkout.sync.watch)
        for text in ("first agent commit", "second agent commit"):
            (checkout.folder / "agent").write_text(text)
            checkout.guest("add", "--", "agent")
            commit = await anyio.to_thread.run_sync(checkout.guest, "commit", "-qm", text)
            assert not commit.stderr
            tip = checkout.guest("rev-parse", "HEAD").stdout.strip()
            assert checkout.host_tip() == tip
            assert run(checkout.repo, "show", f"{tip}:agent") == text
            assert run(checkout.folder, "diff", "--cached", "--binary") == staged
            assert run(checkout.repo, "diff", "--cached", "--binary") == primary
            assert run(checkout.folder, "diff", "--name-only") == "unstaged"
            assert run(checkout.folder, "ls-files", "--others", "--exclude-standard") == "untracked"
            assert (checkout.folder / "unstaged").read_text() == "unstaged by host"
        tasks.cancel_scope.cancel()


@pytest.mark.anyio
@pytest.mark.parametrize("diverged", [True, False], ids=["commits", "staging"])
async def test_conflict_reports_verified_locations_and_preserves_host(
    checkout: Checkout, *, diverged: bool
) -> None:
    (checkout.folder / "agent").write_text("host version")
    run(checkout.folder, "add", "--", "agent")
    if diverged:
        run(checkout.folder, "commit", "-qm", "host commit")
    old_head = checkout.host_tip()
    host_ref = checkout.sync.worktree.ref
    host = HostIndex.open(checkout.sync.worktree)
    index = host.index.read_bytes()
    (checkout.folder / "agent").write_text("agent version")
    checkout.guest("add", "--", "agent")
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(checkout.sync.watch)
        result = await anyio.to_thread.run_sync(checkout.guest, "commit", "-qm", "agent commit")
        tasks.cancel_scope.cancel()
    session_tip = checkout.guest("rev-parse", "HEAD").stdout.strip()
    session_ref = f"refs/qoqpit/recovered/{BRANCH}/{session_tip}"
    assert f"Host: {host_ref} ({old_head})" in result.stderr
    assert f"Session: {session_ref} ({session_tip})" in result.stderr
    assert run(checkout.repo, "rev-parse", session_ref) == session_tip
    assert run(checkout.repo, "show", f"{session_ref}:agent") == "agent version"
    assert run(checkout.repo, "rev-parse", host_ref) == old_head
    assert run(checkout.repo, "show", f"{host_ref}:agent") == (
        "host version" if diverged else "baseline"
    )
    assert host.index.read_bytes() == index
    assert (checkout.folder / "agent").read_text() == "agent version"
    if not diverged:
        assert run(checkout.folder, "show", ":agent") == "host version"


@pytest.mark.anyio
@pytest.mark.parametrize("writer", ["index", "ref"])
async def test_pending_commit_waits_for_a_host_git_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writer: str
) -> None:
    checkout = Checkout.create(tmp_path)
    checkout.sync.prepare()
    host = HostIndex.open(checkout.sync.worktree)
    if writer == "index":
        lock = host.index.with_suffix(".lock")
    else:
        path = run(checkout.repo, "rev-parse", "--path-format=absolute", "--git-path", host.ref)
        lock = Path(path + ".lock")
    lock.write_text("external Git writer")
    observed = anyio.Event()
    real_update = HostIndex.update

    def observe_busy(index: HostIndex, tip: str, recovery: str, journal: Path) -> dict[str, str]:
        try:
            return real_update(index, tip, recovery, journal)
        except IndexBusyError:
            anyio.from_thread.run_sync(observed.set)
            raise

    monkeypatch.setattr(HostIndex, "update", observe_busy)
    (checkout.folder / "agent").write_text("pending agent commit")
    checkout.guest("add", "--", "agent")

    async def commit() -> None:
        result = await anyio.to_thread.run_sync(checkout.guest, "commit", "-qm", "wait for index")
        assert not result.stderr

    async with anyio.create_task_group() as watcher:
        watcher.start_soon(checkout.sync.watch)
        async with anyio.create_task_group() as commands:
            commands.start_soon(commit)
            with anyio.fail_after(4):
                await observed.wait()
            assert lock.read_text() == "external Git writer"
            assert checkout.host_tip() == checkout.sync.worktree.base
            lock.unlink()
        tip = checkout.guest("rev-parse", "HEAD").stdout.strip()
        assert checkout.host_tip() == tip
        watcher.cancel_scope.cancel()


def test_process_loss_after_ref_update_recovers_the_index(tmp_path: Path) -> None:
    checkout = Checkout.create(tmp_path)
    checkout.sync.prepare()
    checkout.host_changes()
    staged = run(checkout.folder, "diff", "--cached", "--binary")
    (checkout.folder / "agent").write_text("commit interrupted during delivery")
    checkout.guest("add", "--", "agent")
    checkout.guest("-c", "core.hooksPath=/dev/null", "commit", "-qm", "interrupted")
    tip = checkout.guest("rev-parse", "HEAD").stdout.strip()
    checkout.guest(
        "bundle",
        "create",
        str(checkout.sync.outbox / f"{tip}.bundle"),
        f"{checkout.sync.worktree.base}..{checkout.sync.worktree.ref}",
    )
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CRASH_AFTER_REF_UPDATE,
            str(checkout.sync.state),
            checkout.sync.worktree.model_dump_json(),
        ],
        timeout=15,
        check=False,
    )
    assert child.returncode == 47
    assert checkout.host_tip() == tip
    index = HostIndex.open(checkout.sync.worktree).index
    assert index.with_suffix(".lock").exists()
    assert (checkout.sync.state / f"{tip}.json").exists()
    checkout.sync.drain()
    assert not index.with_suffix(".lock").exists()
    assert run(checkout.folder, "diff", "--cached", "--binary") == staged
    assert run(checkout.folder, "diff", "--name-only") == "unstaged"
    assert json.loads((checkout.sync.receipts / f"{tip}.json").read_text())["state"] == "published"
    assert checkout.host_tip() == tip


CRASH_AFTER_REF_UPDATE = """
import os
import sys
from pathlib import Path

from qoqpit.kernel import container_git_index
from qoqpit.kernel.container_git import ContainerGit
from qoqpit.kernel.worktrees import Worktree

git = container_git_index.git

def exit_after_ref_update(folder, *args, **kwargs):
    result = git(folder, *args, **kwargs)
    if args[0] == "update-ref" and result.returncode == 0:
        os._exit(47)
    return result

container_git_index.git = exit_after_ref_update
ContainerGit(Path(sys.argv[1]), Worktree.model_validate_json(sys.argv[2])).drain()
"""


@pytest.mark.anyio
@pytest.mark.parametrize("retained", [True, False], ids=["kept-receipt", "lost-receipt"])
async def test_replaying_a_published_commit_keeps_the_host_tip(
    measured_checkout: Checkout, *, retained: bool
) -> None:
    checkout = measured_checkout
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(checkout.sync.watch)
        (checkout.folder / "agent").write_text("publish once")
        checkout.guest("add", "--", "agent")
        commit = await anyio.to_thread.run_sync(checkout.guest, "commit", "-qm", "publish once")
        assert not commit.stderr
        tasks.cancel_scope.cancel()

    tip = checkout.host_tip()
    receipt = checkout.sync.receipts / f"{tip}.json"
    saved = receipt.read_bytes()
    if not retained:
        receipt.unlink()
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(checkout.sync.watch)
        repeated = await anyio.to_thread.run_sync(checkout.guest, "hook", "run", "post-commit")
        tasks.cancel_scope.cancel()
    assert not repeated.stderr
    assert receipt.read_bytes() == saved
    assert list(checkout.sync.outbox.iterdir()) == []
    assert checkout.host_tip() == tip


def test_a_commit_kept_while_the_host_is_unavailable_is_recovered(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tip = pending_agent_commit(checkout, "kept while the host is away")
    with monkeypatch.context() as guest:
        guest.chdir(checkout.folder)
        guest.setenv("GIT_DIR", str(checkout.sync.state / "git"))
        guest.setenv("GIT_WORK_TREE", str(checkout.folder))
        guest.setattr(container_git_hook, "WAIT_SECONDS", 0)
        container_git_hook.handoff(checkout.sync.state)

    assert f"The host has yet to confirm session commit {tip}." in capsys.readouterr().err
    assert checkout.host_tip() == checkout.sync.worktree.base
    assert (checkout.sync.outbox / f"{tip}.bundle").is_file()
    assert not (checkout.sync.receipts / f"{tip}.json").exists()

    reopened = container_git.ContainerGit(checkout.sync.state, checkout.sync.worktree)
    reopened.prepare()
    reopened.drain()
    assert checkout.host_tip() == tip
    assert run(checkout.repo, "show", f"{tip}:agent") == "kept while the host is away"
    assert list(reopened.outbox.iterdir()) == []


def test_a_hook_that_cannot_find_git_explains_that_the_commit_is_kept(
    measured_checkout: Checkout,
) -> None:
    checkout = measured_checkout
    tip = pending_agent_commit(checkout, "only inside the container")
    hook = checkout.sync.receipts / "hooks" / "post-commit"
    result = subprocess.run(
        [sys.executable, str(hook)],
        cwd=checkout.folder,
        env=os.environ | {"PATH": str(checkout.sync.state / "empty-path")},
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    assert result.stderr == (
        "The session commit is saved locally. Git could not confirm the host update.\n"
    )
    assert checkout.guest("rev-parse", "HEAD").stdout.strip() == tip
    assert checkout.host_tip() == checkout.sync.worktree.base


@pytest.mark.anyio
@pytest.mark.parametrize("handoff", ["wrong-ref", "truncated", "too-large"])
async def test_an_invalid_handoff_preserves_the_host_branch_and_reports_the_error(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch, handoff: str
) -> None:
    tip = pending_agent_commit(checkout, "unpublished")
    entry = checkout.sync.outbox / f"{tip}.bundle"
    if handoff == "wrong-ref":
        checkout.guest("branch", "unrelated")
        checkout.guest("bundle", "create", str(entry), "refs/heads/unrelated")
        reason = "Git could not verify the session commit bundle."
    elif handoff == "truncated":
        entry.write_bytes(outgoing_bundle(checkout, tip).read_bytes()[:8])
        reason = "Git could not verify the session commit bundle."
    else:
        checkout.guest("bundle", "create", str(entry), checkout.sync.worktree.ref)
        monkeypatch.setattr(container_git, "MAX_BUNDLE_BYTES", 1)
        reason = "The session commit bundle exceeds the safe import limits."
    checkout.sync.drain()
    checkout.sync.drain()

    assert checkout.host_tip() == checkout.sync.worktree.base
    assert entry.is_file()
    receipt = checkout.sync.receipts / f"{tip}.json"
    assert json.loads(receipt.read_text()) == {"state": "error", "message": reason}

    attempts: list[tuple[str, str]] = []

    async def report(id: str, message: str) -> None:
        attempts.append((id, message))
        if len(attempts) == 1:
            raise OSError("chat unavailable")

    reported: set[str] = set()
    for _ in range(3):
        await checkout.sync.report_notices(report, reported)
    assert attempts == [(tip, reason), (tip, reason)]
    assert reported == {tip}


@pytest.mark.parametrize("changed", [True, False], ids=["changed-worktree", "incomplete-checkout"])
def test_a_session_does_not_replace_changed_or_incomplete_git_state(
    tmp_path: Path, *, changed: bool
) -> None:
    checkout = Checkout.create(tmp_path)
    if changed:
        (checkout.folder / "agent").write_text("new host commit")
        run(checkout.folder, "add", "--", "agent")
        run(checkout.folder, "commit", "-qm", "new host commit")
        reason = "host linked worktree changed"
    else:
        checkout.sync.state.mkdir()
        (checkout.sync.state / "previous-data").touch()
        reason = "private Git checkout is incomplete"
    tip = checkout.host_tip()
    with pytest.raises(PlaceError, match=reason):
        checkout.sync.prepare()
    assert checkout.host_tip() == tip
    if not changed:
        assert (checkout.sync.state / "previous-data").exists()


@pytest.mark.anyio
async def test_a_commit_is_recoverable_when_the_host_checks_out_another_branch(
    measured_checkout: Checkout,
) -> None:
    checkout = measured_checkout
    run(checkout.folder, "switch", "-c", "host-work")
    host = HostIndex.open(checkout.sync.worktree)
    index = host.index.read_bytes()
    original_tip = checkout.host_tip()
    (checkout.folder / "agent").write_text("container work after the switch")
    checkout.guest("add", "--", "agent")
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(checkout.sync.watch)
        result = await anyio.to_thread.run_sync(checkout.guest, "commit", "-qm", "recover")
        tasks.cancel_scope.cancel()

    tip = checkout.guest("rev-parse", "HEAD").stdout.strip()
    recovery = f"refs/qoqpit/recovered/{BRANCH}/{tip}"
    assert "The host checkout changed branches." in result.stderr
    assert f"Host: {checkout.sync.worktree.ref} ({original_tip})" in result.stderr
    assert f"Session: {recovery} ({tip})" in result.stderr
    assert run(checkout.repo, "show", f"{recovery}:agent") == "container work after the switch"
    assert run(checkout.folder, "branch", "--show-current") == "host-work"
    assert checkout.host_tip() == original_tip
    assert host.index.read_bytes() == index


def test_a_primary_checkout_cannot_be_used_as_the_session_git_directory(tmp_path: Path) -> None:
    checkout = Checkout.create(tmp_path)
    tree = checkout.sync.worktree.model_copy(update={"path": str(checkout.repo)})
    unsafe = container_git.ContainerGit(checkout.sync.state, tree)
    with pytest.raises(PlaceError, match="no longer the container session's linked worktree"):
        unsafe.prepare()
    assert not unsafe.state.exists()
    assert checkout.host_tip() == tree.base

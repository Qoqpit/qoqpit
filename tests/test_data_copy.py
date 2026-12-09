"""Changes through the kernel's API reach a private local Git history."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

import anyio
import anyio.to_thread
import pytest

from qoqpit.kernel import copy_files
from qoqpit.kernel.api.table import INTERNAL_ERROR, RpcError
from qoqpit.kernel.copy_destinations import COPY_DESTINATIONS, CopySnapshot
from qoqpit.kernel.copy_state import CopyState
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data import KeptFiles
from qoqpit.kernel.harnesses import HARNESSES, Usage
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.plugin_manifest import Manifest
from qoqpit.kernel.plugins import Plugin
from qoqpit.testing.fake_harness import CAPABILITIES, FakeHarness, Finishes, Says
from qoqpit.testing.places import FakePlace
from tests.copy_support import BACKUP, copy_kernel, git, repository

pytestmark = pytest.mark.anyio
THEME = {"key": "kernel.theme"}
PRIVATE_MARKER = "synthetic-private-value-8721"


async def _until[T](read: Callable[[], Awaitable[T]], matches: Callable[[T], bool]) -> T:
    with anyio.fail_after(10):
        while True:
            value = await read()
            if matches(value):
                return value
            await anyio.sleep(0.02)
    raise AssertionError("the requested change did not arrive")


async def _configure(kernel: Kernel, remote: Path) -> None:
    kernel.copies.delay = 0.2
    await kernel.call("kernel.settings.set", {"key": "git-copy.repository", "value": str(remote)})


async def _history(remote: Path, count: int) -> list[bytes]:
    async def read() -> list[bytes]:
        commits = await git(remote, "rev-list", BACKUP, check=False)
        return commits.stdout.splitlines()

    return await _until(read, lambda revisions: len(revisions) >= count)


async def _file(remote: Path, head: bytes, path: str) -> bytes:
    return (await git(remote, "show", f"{head.decode()}:{path}")).stdout


def _seed_exclusions(data: Path) -> None:
    for name in (
        "notes/odd.json.unreadable.2",
        "plugin-data/sample/kept/secrets.json.bak",
        "plugin-data/sample/kept/.secrets.json.leftover",
        "plugin-data/local-place/launches/identity.json",
        "plugin-data/ona-place/ssh/config",
        ".data-migration/pending.json",
    ):
        path = data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(PRIVATE_MARKER)
    (data / "notes" / "outside.json").symlink_to(data / "plugin-data/ona-place/ssh/config")


async def _conversation(kernel: Kernel, work: Path) -> str:
    session = await kernel.call(
        "kernel.sessions.create", {"harness": "fake", "place": "safe", "folder": str(work)}
    )
    session_id: str = session["id"]
    await kernel.call("kernel.sessions.send", {"id": session_id, "text": "First message"})
    await _until(
        lambda: kernel.call("kernel.sessions.chat", {"id": session_id}),
        lambda chat: any(event["text"] == "Synthetic answer" for event in chat["events"]),
    )
    return session_id


async def test_changes_to_kept_data_share_one_commit_and_leave_secrets_out(tmp_path: Path) -> None:
    data = tmp_path / "data"
    remote = await repository(tmp_path)
    kernel = copy_kernel(tmp_path, data)
    harness = FakeHarness(
        capabilities=replace(CAPABILITIES, terminal=True),
        answer=lambda _: [
            Says("Synthetic answer", Usage("synthetic-answer", "fake-small", 3, 0, 0, 2)),
            Finishes(),
        ],
    )
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", FakePlace("safe"))
    store = Plugin(kernel, Manifest(id="sample", name="Sample", version="1", api="v1"), data).store
    key = (uuid4().hex + uuid4().hex).encode()
    async with kernel.running():
        await _configure(kernel, remote)
        [initial] = await _history(remote, 1)
        _seed_exclusions(data)
        (data / "secrets.json").write_text(json.dumps({"shared": {"sample": PRIVATE_MARKER}}))
        (data / "message-key").write_bytes(key)
        await kernel.call("kernel.settings.set", {**THEME, "value": "dark"})
        note = await kernel.call(
            "kernel.notes.create", {"title": "Kept note", "content": "<p>First</p>"}
        )
        note_id = note["id"]
        await kernel.call(
            "kernel.notes.write", {"id": note_id, "base": 1, "content": "<p>Second</p>"}
        )
        session_id = await _conversation(kernel, tmp_path)
        await store.write("opt-in.json", {"enabled": True}, copy=True)
        await store.write("private.json", {"token": PRIVATE_MARKER})
        head, predecessor = await _history(remote, 2)
        assert predecessor == initial

    assert b'"dark"' in await _file(remote, head, "data/settings.json")
    assert b"<p>Second</p>" in await _file(remote, head, f"data/notes/{note_id}.json")
    assert b"<p>First</p>" in await _file(remote, head, f"data/note-versions/{note_id}/1.json")
    assert b"<p>Second</p>" in await _file(remote, head, f"data/note-versions/{note_id}/2.json")
    assert session_id.encode() in await _file(remote, head, "data/sessions.json")
    chat = await _file(remote, head, f"data/chats/{session_id}.jsonl")
    assert b"First message" in chat
    assert b"Synthetic answer" in chat
    assert b"true" in await _file(remote, head, "data/plugin-data/sample/kept/opt-in.json")
    for revision in (initial, head):
        names = (await git(remote, "ls-tree", "-r", "--name-only", revision.decode())).stdout
        assert not any(
            name in names
            for name in (
                b"secrets.json",
                b"message-key",
                b"outside.json",
                b".unreadable",
                b"private.json",
                b"/ssh/",
            )
        )
        for name in names.decode().splitlines():
            content = await _file(remote, revision, name)
            assert PRIVATE_MARKER.encode() not in content
            assert key not in content


async def test_refused_copy_retries_without_undoing_public_writes(tmp_path: Path) -> None:
    remote = await repository(tmp_path)
    hook = remote / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o700)
    data = tmp_path / "data"
    kernel = copy_kernel(tmp_path, data)
    kernel.copies.retry = 0.08
    async with kernel.running():
        await _configure(kernel, remote)

        async def failure() -> str | None:
            status = await kernel.call("kernel.copies.status")
            assert status["configured"] is True
            reason: str | None = status["lastFailure"]
            return reason

        assert "Git refused" in (await _until(failure, bool) or "")
        await kernel.call("kernel.settings.set", {**THEME, "value": "dark"})
        assert (await kernel.call("kernel.settings.get", THEME))["value"] == "dark"
        assert '"dark"' in (data / "settings.json").read_text()
        assert (await git(remote, "rev-list", BACKUP, check=False)).returncode != 0
        hook.unlink()
        [head] = await _history(remote, 1)
        assert b'"dark"' in await _file(remote, head, "data/settings.json")
        await _until(failure, lambda error: error is None)
        status = await kernel.call("kernel.copies.status")
        assert status["lastSuccess"] is not None
        assert status["secretsIncluded"] is False

    reopened = copy_kernel(tmp_path, data)
    await reopened.start()
    assert await reopened.call("kernel.copies.status") == status


async def test_copy_status_reads_one_outcome_during_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = await repository(tmp_path)
    hook = remote / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o700)
    data = tmp_path / "data"
    kernel = copy_kernel(tmp_path, data)
    kernel.copies.retry = 0.08
    stored = anyio.Event()
    release = anyio.Event()
    record = kernel.copies._record  # noqa: SLF001 - pause after durably writing the outcome

    async def hold_success(data: Path, state: CopyState) -> None:
        await record(data, state)
        if any(position.saved and not position.pending for position in state.destinations.values()):
            stored.set()
            await release.wait()

    monkeypatch.setattr(kernel.copies, "_record", hold_success)
    async with kernel.running():
        await _configure(kernel, remote)

        async def status() -> Any:
            return await kernel.call("kernel.copies.status")

        failed = await _until(status, lambda result: result["lastFailure"] is not None)
        assert failed["lastSuccess"] is None
        hook.unlink()
        with anyio.fail_after(10):
            await stored.wait()
        with anyio.move_on_after(0.25):
            during = await status()
            assert during["lastSuccess"] is None or during["lastFailure"] is None
        release.set()
        kept = await _until(status, lambda result: result["lastSuccess"] is not None)
        assert kept["lastFailure"] is None
        [head] = await _history(remote, 1)

        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o700)
        await kernel.call("kernel.settings.set", {**THEME, "value": "dark"})
        refused = await _until(status, lambda result: result["lastFailure"] is not None)
        assert "Git refused" in refused["lastFailure"]
        assert refused["lastSuccess"] == kept["lastSuccess"]
        assert await _history(remote, 1) == [head]

    restarted = copy_kernel(tmp_path, data)
    await restarted.start()
    assert await restarted.call("kernel.copies.status") == refused


async def test_a_large_file_is_reported_and_the_history_keeps_advancing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    remote = await repository(tmp_path)
    kernel = copy_kernel(tmp_path, data)
    monkeypatch.setattr(copy_files, "MAX_BYTES", 4096)
    folder = data / "plugin-data" / "sample" / "kept"
    folder.mkdir(parents=True)
    (folder / "large.json").write_bytes(b"x" * (4096 + 1))
    async with kernel.running():
        await _configure(kernel, remote)
        [first] = await _history(remote, 1)
        assert b"plugin-data/sample/kept/large.json" in await _file(remote, first, "copy.json")
        names = (await git(remote, "ls-tree", "-r", "--name-only", BACKUP)).stdout
        assert b"large.json" not in names
        (folder / "large.json").unlink()
        await kernel.call("kernel.settings.set", {**THEME, "value": "dark"})
        second, previous = await _history(remote, 2)
        assert previous == first
        assert b"large.json" not in await _file(remote, second, "copy.json")


async def test_a_copy_waits_until_a_note_and_its_version_are_both_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    remote = await repository(tmp_path)
    kernel = copy_kernel(tmp_path, data)
    version_kept = Event()
    release_write = Event()
    copy_saw_write = anyio.Event()
    generation = kernel.data_writer.generation
    keep_json = KeptFiles.json

    def observe_generation() -> int | None:
        value = generation()
        if value is None and version_kept.is_set():
            copy_saw_write.set()
        return value

    def pause_after_version(files: KeptFiles, path: Path, content: dict[str, Any]) -> None:
        keep_json(files, path, content)
        if path.name == "2.json" and path.parent.parent == data / "note-versions":
            version_kept.set()
            assert release_write.wait(10)

    monkeypatch.setattr(KeptFiles, "json", pause_after_version)
    monkeypatch.setattr(kernel.data_writer, "generation", observe_generation)
    async with kernel.running(), anyio.create_task_group() as tasks:
        await _configure(kernel, remote)
        note = await kernel.call(
            "kernel.notes.create", {"title": "Kept note", "content": "<p>First</p>"}
        )
        note_id = note["id"]
        [first] = await _history(remote, 1)
        tasks.start_soon(
            kernel.call,
            "kernel.notes.write",
            {
                "id": note_id,
                "base": 1,
                "content": "<p>Second</p>",
            },
        )
        try:
            assert await anyio.to_thread.run_sync(version_kept.wait, 5)
            assert "<p>First</p>" in (data / "notes" / f"{note_id}.json").read_text()
            assert "<p>Second</p>" in (data / "note-versions" / note_id / "2.json").read_text()
            await kernel.call("kernel.settings.set", {**THEME, "value": "dark"})
            with anyio.fail_after(5):
                await copy_saw_write.wait()
            assert await _history(remote, 1) == [first]
        finally:
            release_write.set()
        second, previous = await _history(remote, 2)
        assert previous == first

    note_path = f"data/notes/{note_id}.json"
    old_version = f"data/note-versions/{note_id}/1.json"
    new_version = f"data/note-versions/{note_id}/2.json"
    assert b"<p>First</p>" in await _file(remote, first, note_path)
    assert b"<p>First</p>" in await _file(remote, first, old_version)
    assert not (await git(remote, "ls-tree", first.decode(), "--", new_version)).stdout
    assert b"<p>Second</p>" in await _file(remote, second, note_path)
    assert b"<p>First</p>" in await _file(remote, second, old_version)
    assert b"<p>Second</p>" in await _file(remote, second, new_version)


async def test_an_existing_copy_rejects_another_data_folder(tmp_path: Path) -> None:
    remote = await repository(tmp_path)
    original = copy_kernel(tmp_path, tmp_path / "original")
    async with original.running():
        await _configure(original, remote)
        [head] = await _history(remote, 1)

    other_data = tmp_path / "other"
    other = copy_kernel(tmp_path, other_data)
    async with other.running():
        await _configure(other, remote)
        await other.call("kernel.settings.set", {**THEME, "value": "dark"})

        async def failure() -> str | None:
            return other.copies.last_failure

        assert "another installation" in (await _until(failure, bool) or "")
        assert '"dark"' in (other_data / "settings.json").read_text()
        assert await _history(remote, 1) == [head]


async def test_a_failed_note_write_does_not_copy_an_unpublished_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    remote = await repository(tmp_path)
    kernel = copy_kernel(tmp_path, data)
    async with kernel.running():
        await _configure(kernel, remote)
        note = await kernel.call(
            "kernel.notes.create", {"title": "Kept note", "content": "<p>First</p>"}
        )
        note_id = note["id"]
        current = data / "notes" / f"{note_id}.json"
        [first] = await _history(remote, 1)
        keep_json = KeptFiles.json

        def refuse_current(files: KeptFiles, path: Path, content: dict[str, Any]) -> None:
            if path == current:
                raise OSError("synthetic disk failure")
            keep_json(files, path, content)

        with monkeypatch.context() as patch:
            patch.setattr(KeptFiles, "json", refuse_current)
            with pytest.raises(RpcError) as error:
                await kernel.call(
                    "kernel.notes.write", {"id": note_id, "base": 1, "content": "<p>Second</p>"}
                )
        assert error.value.code == INTERNAL_ERROR
        uncommitted = f"note-versions/{note_id}/2.json"
        assert (data / uncommitted).is_file()
        await kernel.call("kernel.settings.set", {**THEME, "value": "dark"})
        second, previous = await _history(remote, 2)
        assert previous == first
        assert b"<p>First</p>" in await _file(remote, second, f"data/notes/{note_id}.json")
        assert b"<p>First</p>" in await _file(
            remote, second, f"data/note-versions/{note_id}/1.json"
        )
        assert not (
            await git(remote, "ls-tree", second.decode(), "--", f"data/{uncommitted}")
        ).stdout


async def test_new_writes_cannot_advance_a_branch_that_moved(tmp_path: Path) -> None:
    remote = await repository(tmp_path)
    kernel = copy_kernel(tmp_path, tmp_path / "data")
    async with kernel.running():
        await _configure(kernel, remote)
        [first] = await _history(remote, 1)
        destination = kernel.contributions.of(COPY_DESTINATIONS)["git"].implementation
        initial = await destination.latest(str(remote))
        assert initial is not None
        advanced = await destination.keep(
            str(remote), CopySnapshot(initial.installation, {}), expected=initial
        )
        await kernel.call("kernel.settings.set", {**THEME, "value": "light"})

        async def failure() -> str | None:
            return kernel.copies.last_failure

        assert "destination moved" in (await _until(failure, bool) or "")
        assert await _history(remote, 2) == [advanced.revision.encode(), first]

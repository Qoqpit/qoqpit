"""A refused copy preserves both previously kept data and the ability to retry."""

import json
import os
import stat
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from threading import Event
from typing import Any

import anyio
import pytest
from cryptography.exceptions import UnsupportedAlgorithm

from qoqpit.kernel import copy_encryption
from qoqpit.kernel.copy_destinations import COPY_DESTINATIONS
from qoqpit.kernel.copy_restore import COMPLETE
from qoqpit.kernel.copy_state import INSTALLATION
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data import KeptFiles
from qoqpit.testing.copy_destinations import FakeCopies
from tests.copy_support import BACKUP, copy_kernel, git, repository
from tests.kernel import StartKernel

pytestmark = pytest.mark.anyio
SET = "kernel.settings.set"
THEME = "kernel.theme"
REPOSITORY = "git-copy.repository"
STATUS = "kernel.copies.status"


async def _status_when(kernel: Kernel, ready: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
    with anyio.fail_after(10):
        while True:
            state: dict[str, Any] = await kernel.call(STATUS)
            if ready(state):
                return state
            await anyio.sleep(0.02)
    raise AssertionError("the copy outcome did not arrive")


async def test_retry_acknowledges_the_same_git_revision_when_only_the_local_ack_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = await repository(tmp_path)
    data = tmp_path / "data"
    kernel = copy_kernel(tmp_path, data)
    kernel.copies.delay = 0.15
    kernel.copies.retry = 0.2
    recovered_disk = Event()
    keep_json = KeptFiles.json

    def refuse_success(files: KeptFiles, path: Path, value: dict[str, Any]) -> None:
        if (
            path == data / INSTALLATION
            and not recovered_disk.is_set()
            and any(position["saved"] for position in value["destinations"].values())
        ):
            raise OSError("synthetic local write failure after Git accepted the copy")
        keep_json(files, path, value)

    monkeypatch.setattr(KeptFiles, "json", refuse_success)
    async with kernel.running():
        await kernel.call(SET, {"key": THEME, "value": "dark"})
        await kernel.call(SET, {"key": REPOSITORY, "value": str(remote)})
        failure = await _status_when(kernel, lambda value: value["lastFailure"] is not None)
        assert "data folder" in failure["lastFailure"]
        assert failure["lastSuccess"] is None
        accepted = (await git(remote, "rev-list", BACKUP)).stdout
        assert len(accepted.splitlines()) == 1
        assert b'"dark"' in (await git(remote, "show", f"{BACKUP}:data/settings.json")).stdout

        recovered_disk.set()
        await _status_when(kernel, lambda value: value["lastSuccess"] is not None)
        assert (await kernel.call(STATUS))["lastFailure"] is None
        assert (await git(remote, "rev-list", BACKUP)).stdout == accepted

    restarted = copy_kernel(tmp_path, data)
    await restarted.start()
    state = await restarted.call(STATUS)
    assert state["lastSuccess"] is not None
    assert state["lastFailure"] is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("installation", 42),
        ("restored_from", "unrecognized-destination"),
        ("revision", 123),
        ("failure", {}),
        ("saved", {"at": "2026-03-16T10:00:00", "secrets": False, "omitted": []}),
        ("saved", {"at": "2026-03-16T10:00:00+00:00", "secrets": False, "omitted": [42]}),
    ],
)
async def test_corrupt_local_copy_metadata_is_refused_without_losing_git_history(
    tmp_path: Path, field: str, value: Any, caplog: pytest.LogCaptureFixture
) -> None:
    remote = await repository(tmp_path)
    data = tmp_path / "data"
    first = copy_kernel(tmp_path, data)
    first.copies.delay = 0.05
    async with first.running():
        await first.call(SET, {"key": REPOSITORY, "value": str(remote)})
        original = await _status_when(first, lambda state: state["lastSuccess"] is not None)
    identity = data / INSTALLATION
    kept = identity.read_bytes()
    history = (await git(remote, "rev-list", BACKUP)).stdout
    damaged = json.loads(kept)
    if field in {"installation", "restored_from"}:
        damaged[field] = value
    else:
        [position] = damaged["destinations"].values()
        position[field] = value
    corrupted = json.dumps(damaged).encode()
    identity.write_bytes(corrupted)

    restarted = copy_kernel(tmp_path, data)
    restarted.copies.delay = 0.05
    async with restarted.running():
        refused = await restarted.call(STATUS)
        assert "local copy identity is unreadable" in refused["lastFailure"]
        assert refused["lastSuccess"] is None
        await restarted.call(SET, {"key": THEME, "value": "dark"})
        with anyio.fail_after(10):
            while "Could not record the backup failure" not in caplog.text:  # noqa: ASYNC110 - watch the worker's diagnostics
                await anyio.sleep(0.02)
        assert identity.read_bytes() == corrupted
        assert (await git(remote, "rev-list", BACKUP)).stdout == history
        assert (await restarted.call("kernel.settings.get", {"key": THEME}))["value"] == "dark"

        identity.write_bytes(kept)
        await restarted.call(SET, {"key": THEME, "value": "light"})
        await _status_when(
            restarted,
            lambda state: (
                state["lastSuccess"] is not None and state["lastSuccess"] != original["lastSuccess"]
            ),
        )
        assert (await restarted.call(STATUS))["lastFailure"] is None
        assert (await git(remote, "rev-list", BACKUP)).stdout.splitlines()[
            1:
        ] == history.splitlines()
        assert b'"light"' in (await git(remote, "show", f"{BACKUP}:data/settings.json")).stdout


async def test_two_destinations_refuse_copies_until_one_is_selected(tmp_path: Path) -> None:
    remote = await repository(tmp_path)
    kernel = copy_kernel(tmp_path, tmp_path / "data")
    kernel.copies.delay = 0.1
    memory = FakeCopies(lambda: "synthetic private copy")
    kernel.contributions.add(COPY_DESTINATIONS, "fake-copy", memory)
    await kernel.start()
    await kernel.call(SET, {"key": REPOSITORY, "value": str(remote)})

    async with kernel.running():
        refused = await _status_when(kernel, lambda state: state["lastFailure"] is not None)
        assert refused["configured"] is True
        assert refused["lastSuccess"] is None
        assert "more than one is set" in refused["lastFailure"]
        assert await memory.latest(memory.address) is None
        assert (await git(remote, "rev-list", BACKUP, check=False)).returncode != 0

        await kernel.call("kernel.settings.reset", {"key": REPOSITORY})
        await kernel.call(SET, {"key": THEME, "value": "dark"})
        saved = await _status_when(kernel, lambda state: state["lastSuccess"] is not None)
        assert saved["lastFailure"] is None
        head = await memory.latest(memory.address)
        assert head is not None
        copy = await memory.read(memory.address, expected=head)
        assert b'"dark"' in copy.files[PurePosixPath("settings.json")].content
        assert (await git(remote, "rev-list", BACKUP, check=False)).returncode != 0


async def test_retry_uses_the_same_destination_when_git_becomes_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = await repository(tmp_path)
    kernel = copy_kernel(tmp_path, tmp_path / "data")
    kernel.copies.delay = 0.1
    kernel.copies.retry = 0.1
    search = os.environ["PATH"]
    empty = tmp_path / "no-tools"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    async with kernel.running():
        await kernel.call(SET, {"key": REPOSITORY, "value": str(remote)})
        failed = await _status_when(kernel, lambda state: state["lastFailure"] is not None)
        assert "check that it is installed" in failed["lastFailure"]
        assert failed["lastSuccess"] is None
        await kernel.call(SET, {"key": THEME, "value": "dark"})
        assert (await kernel.call("kernel.settings.get", {"key": THEME}))["value"] == "dark"

        monkeypatch.setenv("PATH", search)
        saved = await _status_when(kernel, lambda state: state["lastSuccess"] is not None)
        assert saved["lastFailure"] is None
        assert len((await git(remote, "rev-list", BACKUP)).stdout.splitlines()) == 1
        assert b'"dark"' in (await git(remote, "show", f"{BACKUP}:data/settings.json")).stdout


async def test_protected_copies_handle_a_limit_and_a_temporary_encryption_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = await repository(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    secrets = data / "secrets.json"
    secrets.write_text(json.dumps({"shared": {"synthetic": "x" * 512}}))
    kernel = copy_kernel(tmp_path, data)
    kernel.copies.delay = 0.1
    kernel.copies.retry = 0.1
    kernel.copies.passphrase = b"synthetic backup phrase"
    monkeypatch.setattr(copy_encryption, "MAX_COPY_FILE_BYTES", 512)

    def unsupported(**_parameters: Any) -> None:
        raise UnsupportedAlgorithm("synthetic unsupported encryption")

    async with kernel.running():
        await kernel.call(SET, {"key": REPOSITORY, "value": str(remote)})
        initial = await _status_when(kernel, lambda state: state["lastSuccess"] is not None)
        assert initial["secretsIncluded"] is False
        assert initial["omitted"] == ["secrets.json"]
        history = (await git(remote, "rev-list", BACKUP)).stdout

        value = b"synthetic-key-small-enough-for-encryption"
        secrets.write_text(json.dumps({"shared": {"synthetic": value.decode()}}))
        with monkeypatch.context() as patch:
            patch.setattr(copy_encryption, "Argon2id", unsupported)
            await kernel.call(SET, {"key": THEME, "value": "dark"})
            failed = await _status_when(kernel, lambda state: state["lastFailure"] is not None)
            assert "Copy encryption is unavailable" in failed["lastFailure"]
            assert failed["lastSuccess"] == initial["lastSuccess"]
            assert (await git(remote, "rev-list", BACKUP)).stdout == history
            assert (await kernel.call("kernel.settings.get", {"key": THEME}))["value"] == "dark"

        saved = await _status_when(kernel, lambda state: state["secretsIncluded"] is True)
        assert saved["lastFailure"] is None
        assert saved["omitted"] == []
        assert (await git(remote, "rev-list", BACKUP)).stdout.splitlines()[
            1:
        ] == history.splitlines()
        encrypted = (
            await git(remote, "show", f"{BACKUP}:data/private-copy-v1/secrets.json")
        ).stdout
        assert encrypted
        assert value not in encrypted


def test_restore_preserves_a_kept_plugin_executable_and_skips_a_symbolic_link(
    tmp_path: Path, start_kernel: StartKernel
) -> None:
    relative = "plugins/example/support/tool"
    content = b"#!/bin/sh\nexit 0\n"

    async def keep_plugin() -> Path:
        remote = await repository(tmp_path)
        data = tmp_path / "source"
        tool = data / relative
        tool.parent.mkdir(parents=True)
        tool.write_bytes(content)
        tool.chmod(0o700)
        unrelated = tmp_path / "unrelated"
        unrelated.write_bytes(b"outside the copy\n")
        tool.with_name("link").symlink_to(unrelated)
        kernel = copy_kernel(tmp_path, data)
        kernel.copies.delay = 0.1
        async with kernel.running():
            await kernel.call(SET, {"key": REPOSITORY, "value": str(remote)})
            await _status_when(kernel, lambda state: state["lastSuccess"] is not None)
        entries = (await git(remote, "ls-tree", "-r", BACKUP, "--", "data/plugins")).stdout
        assert entries.startswith(b"100755 blob ")
        assert entries.splitlines()[0].endswith(relative.encode())
        assert len(entries.splitlines()) == 1
        return remote

    remote = anyio.run(keep_plugin)
    restored = start_kernel("--restore-from", str(remote))
    tool = restored.data / relative
    assert tool.read_bytes() == content
    assert stat.S_IMODE(tool.stat().st_mode) == 0o700
    assert not tool.with_name("link").exists(follow_symlinks=False)
    assert restored.stop() == 0


def test_restart_refuses_a_completed_journal_that_points_outside_the_profile(
    tmp_path: Path, start_kernel: StartKernel
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    other = tmp_path / "outside"
    other.mkdir()
    marker = other / "kept.txt"
    marker.write_text("unrelated data")
    journal = data / COMPLETE
    journal.symlink_to(other, target_is_directory=True)

    refused = start_kernel(wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "restore journal must stay inside the data folder" in refused.log.read_text()
    assert journal.is_symlink()
    assert marker.read_text() == "unrelated data"


def test_restore_refuses_a_profile_with_an_unrelated_directory(
    tmp_path: Path, start_kernel: StartKernel
) -> None:
    remote = anyio.run(repository, tmp_path)
    other = tmp_path / "data" / "existing"
    other.mkdir(parents=True)
    refused = start_kernel("--restore-from", str(remote), wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "already contains data" in refused.log.read_text()
    assert other.is_dir()
    assert not list(other.iterdir())

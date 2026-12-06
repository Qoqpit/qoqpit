"""A normal Git copy and restore over SSH, entirely on a disposable loopback account."""

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.copy_destinations import MAX_COPY_FILE_BYTES
from qoqpit.kernel.copy_restore import RESTORE
from qoqpit.kernel.core import Kernel
from tests.copy_support import BACKUP, copy_kernel, git, repository
from tests.kernel import StartKernel
from tests.ssh_place import ALIAS, computer, script

REPOSITORY = "git-copy.repository"
LARGE = "plugin-data/sample/kept/large.json"
STATUS = "kernel.copies.status"
CREDENTIAL_URL = "https://synthetic-user:synthetic-secret@example.invalid/private.git"


async def _status(kernel: Kernel, key: str) -> dict[str, Any]:
    with anyio.fail_after(10):
        while True:
            found: dict[str, Any] = await kernel.call(STATUS)
            if found[key]:
                return found
            await anyio.sleep(0.03)
    raise AssertionError(f"the copy status did not report {key}")


async def _save_after_refusal(tmp_path: Path, remote: Path, address: str) -> None:
    hook = remote / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    script(hook, "exit 1")
    data = tmp_path / "source"
    entry = data / LARGE
    entry.parent.mkdir(parents=True)
    with entry.open("wb") as stream:
        stream.truncate(MAX_COPY_FILE_BYTES + 1)
    kernel = copy_kernel(tmp_path, data)
    kernel.copies.delay = 0.1
    kernel.copies.retry = 0.2
    async with kernel.running():
        assert not (await kernel.call(STATUS))["configured"]
        await kernel.call("kernel.settings.set", {"key": REPOSITORY, "value": address})
        failed = await _status(kernel, "lastFailure")
        assert failed["configured"]
        assert "Git refused" in failed["lastFailure"]
        await kernel.call("kernel.settings.set", {"key": "kernel.theme", "value": "dark"})
        assert (await kernel.call("kernel.settings.get", {"key": "kernel.theme"}))[
            "value"
        ] == "dark"
        assert (await git(remote, "rev-parse", "--verify", BACKUP, check=False)).returncode != 0
        hook.unlink()
        kept = await _status(kernel, "lastSuccess")
        assert kept["lastFailure"] is None
        assert kept["secretsIncluded"] is False
        assert kept["omitted"] == [LARGE]
        paths = await git(remote, "ls-tree", "-r", "--name-only", BACKUP)
        assert LARGE.encode() not in paths.stdout


def test_remote_copy_retries_after_refusal_and_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, start_kernel: StartKernel
) -> None:
    ssh = tmp_path / "ssh"
    ssh.mkdir()
    with computer(ssh, monkeypatch) as machine:
        remote = anyio.run(repository, machine.home)
        address = f"ssh://{ALIAS}{remote.as_posix()}"
        anyio.run(_save_after_refusal, tmp_path, remote, address)
        restored = start_kernel("--restore-from", address)
        try:
            response = restored.call("kernel.settings.get", {"key": "kernel.theme"})
            assert response["result"]["value"] == "dark"
            assert not (restored.data / LARGE).exists()
            status = restored.call(STATUS)["result"]
            assert status["lastSuccess"] is not None
            assert status["omitted"] == [LARGE]
        finally:
            assert restored.stop() == 0


@pytest.mark.anyio
async def test_repository_setting_keeps_credentials_out_of_the_kept_settings(
    tmp_path: Path,
) -> None:
    kernel = copy_kernel(tmp_path, tmp_path / "source")
    await kernel.start()
    with pytest.raises(RpcError, match="Invalid value") as refused:
        await kernel.call("kernel.settings.set", {"key": REPOSITORY, "value": CREDENTIAL_URL})
    assert "synthetic-secret" not in str(refused.value.data)
    assert (await kernel.call("kernel.settings.get", {"key": REPOSITORY}))["value"] == ""


def test_restore_does_not_journal_an_address_with_credentials(start_kernel: StartKernel) -> None:
    refused = start_kernel("--restore-from", CREDENTIAL_URL, wait=False)
    assert refused.process.wait(timeout=10) == 1
    output = refused.log.read_text()
    assert "use your existing Git login" in output
    assert "synthetic-secret" not in output
    assert not (refused.data / RESTORE).exists()


def test_restore_refuses_an_explicit_empty_backup_address(start_kernel: StartKernel) -> None:
    refused = start_kernel("--restore-from", " ", wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "Give a Git backup address" in refused.log.read_text()
    assert not (refused.data / RESTORE).exists()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "address",
    [
        "../private.git",
        "git@example.invalid:path with spaces.git",
        "git@example.invalid:private\tname.git",
        "ssh://[bad-address/private.git",
        "ssh://git@example.invalid:0/private.git",
        "ssh://bad!user@example.invalid/private.git",
        "https://example.invalid/private.git?parameter=value",
        "git://example.invalid/private.git",
    ],
)
async def test_invalid_backup_address_leaves_the_setting_unset(
    tmp_path: Path, address: str
) -> None:
    kernel = copy_kernel(tmp_path, tmp_path / "source")
    await kernel.start()
    with pytest.raises(RpcError, match="Invalid value") as refused:
        await kernel.call("kernel.settings.set", {"key": REPOSITORY, "value": address})
    assert "Use an absolute local path" in str(refused.value.data)
    assert (await kernel.call("kernel.settings.get", {"key": REPOSITORY}))["value"] == ""


@pytest.mark.anyio
async def test_existing_ssh_login_name_can_be_kept_in_the_backup_address(tmp_path: Path) -> None:
    kernel = copy_kernel(tmp_path, tmp_path / "source")
    await kernel.start()
    address = "git@example.invalid:private.git"
    await kernel.call("kernel.settings.set", {"key": REPOSITORY, "value": address})
    assert (await kernel.call("kernel.settings.get", {"key": REPOSITORY}))["value"] == address


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("no-manifest", "readable Git backup branch"),
        ("naive-date", "readable Git backup branch"),
        ("unsupported-version", "readable Git backup branch"),
        ("non-text-omitted-name", "readable Git backup branch"),
        ("bad-omitted-name", "readable Git backup branch"),
        ("non-file-entry", "readable Git backup branch"),
        ("non-text-path", "readable Git backup branch"),
        ("sha256-repository", "supported backup revision format"),
        ("unmanaged-file", "outside the kept data"),
        ("older-copy", None),
    ],
)
def test_restore_checks_the_git_manifest_and_payload_before_installing(
    tmp_path: Path, start_kernel: StartKernel, case: str, message: str | None
) -> None:
    async def keep_copy() -> Path:
        options = ("--object-format=sha256",) if case == "sha256-repository" else ()
        if options:
            remote = tmp_path / "sha256.git"
            await git(tmp_path, "init", "--bare", "--template=", *options, str(remote))
        else:
            remote = await repository(tmp_path)
        work = tmp_path / "writer"
        files = work / "data"
        files.mkdir(parents=True)
        await git(work, "init", "--template=", *options, "-b", BACKUP.removeprefix("refs/heads/"))
        manifest: dict[str, Any] = {"version": 1, "installation": uuid4().hex, "omitted": []}
        overrides: dict[str, dict[str, Any]] = {
            "naive-date": {"created": "2026-02-01T10:00:00"},
            "unsupported-version": {"version": 2},
            "non-text-omitted-name": {"omitted": [42]},
            "bad-omitted-name": {"omitted": ["../another-folder/file"]},
        }
        manifest.update(overrides.get(case, {}))
        if case != "no-manifest":
            (work / "copy.json").write_text(json.dumps(manifest))
        if case == "non-file-entry":
            (files / "settings.json").symlink_to("another-file")
        else:
            (files / "settings.json").write_text('{"shared":{"kernel.theme":"dark"}}')
        if case == "non-text-path":
            (files / os.fsdecode(b"kept-\xff.json")).write_text("{}")
        if case == "unmanaged-file":
            (files / "not-kept.json").write_text("{}")
        await git(work, "add", "--all")
        await git(
            work,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "Seed a private Git copy",
        )
        await git(work, "push", str(remote), f"HEAD:{BACKUP}")
        return remote

    remote = anyio.run(keep_copy)
    if message is None:
        restored = start_kernel("--restore-from", str(remote))
        assert (
            restored.call("kernel.settings.get", {"key": "kernel.theme"})["result"]["value"]
            == "dark"
        )
        assert restored.stop() == 0
        return

    refused = start_kernel("--restore-from", str(remote), wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert message in refused.log.read_text()
    assert not (refused.data / "settings.json").exists()


def test_restore_explains_that_a_private_repository_has_no_copy(
    tmp_path: Path, start_kernel: StartKernel
) -> None:
    remote = anyio.run(repository, tmp_path)
    refused = start_kernel("--restore-from", str(remote), wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "The repository has no copy" in refused.log.read_text()
    assert not (refused.data / "settings.json").exists()

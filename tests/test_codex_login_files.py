"""Verify Codex's file checks and atomic install with made-up credentials."""

import errno
import os
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from tests.codex import load
from tests.codex_login import LOCAL_TOKENS, REMOTE_TOKENS, auth, write_auth

FILES = load("login_files")


@pytest.fixture(autouse=True)
def isolate_system_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    system = tmp_path / "system"
    system.mkdir()
    monkeypatch.setattr(FILES, "SYSTEM_CODEX_DIRECTORY", system)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("config.toml", 'model_provider = "other"'),
        ("config.toml", 'forced_chatgpt_workspace_id = "other"'),
        ("config.toml", 'openai_base_url = "https://gateway.invalid/v1"'),
        ("requirements.toml", 'cli_auth_credentials_store = "keyring"'),
        ("requirements.toml", 'allowed_login_methods = ["api"]'),
        ("requirements.toml", 'allowed_chatgpt_workspaces = ["other"]'),
        ("requirements.toml", 'chatgpt_base_url = "https://gateway.invalid"'),
        ("requirements.toml", '[config_server]\nbase_url = "https://gateway.invalid"'),
    ],
)
def test_system_login_constraints(name: str, content: str) -> None:
    (FILES.SYSTEM_CODEX_DIRECTORY / name).write_text(content)
    assert not FILES.native_file_account(Path.home() / ".codex")


@pytest.mark.parametrize(("name", "value"), [("OPENAI_API_KEY", "fake"), ("CODEX_API_KEY", "fake")])
def test_explicit_environment_authentication_is_protected(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(name, value)
    assert not FILES.native_file_account(Path.home() / ".codex")


@pytest.mark.parametrize("data", [b"{}", b"null", b'{"auth_mode": "chatgpt"}'])
def test_login_requires_an_owner_only_chatgpt_file(tmp_path: Path, data: bytes) -> None:
    path = write_auth(tmp_path, data)
    with pytest.raises(ValueError, match="ChatGPT"):
        FILES.chatgpt_file(path)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="not private"):
        FILES.chatgpt_file(path)
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(OSError, match=os.strerror(errno.ELOOP)) as error:
        FILES.chatgpt_file(link)
    assert error.value.errno == errno.ELOOP


def test_file_created_at_the_last_moment_keeps_its_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = tmp_path / "kernel"
    kernel.mkdir()
    source = write_auth(kernel, auth(LOCAL_TOKENS))
    remote = tmp_path / "remote"
    remote.mkdir()
    own = auth(REMOTE_TOKENS)
    link = os.link
    statuses = iter([FILES.SIGNED_OUT, FILES.SIGNED_OUT, FILES.SIGNED_IN])

    def raced(source: str, target: Path, *, follow_symlinks: bool) -> None:
        assert write_auth(remote, own) == target
        link(source, target, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(FILES, "native_status", lambda: next(statuses))
    monkeypatch.setattr(FILES.os, "link", raced)
    assert FILES.install(source, remote / ".codex") == FILES.SIGNED_IN
    assert (remote / ".codex" / "auth.json").read_bytes() == own
    assert not list((remote / ".codex").glob(".qoqpit-auth-*"))


def test_native_account_directory_is_used_even_when_signed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "other-home"))
    monkeypatch.setattr(FILES, "native_status", lambda: FILES.SIGNED_OUT)
    assert FILES.probe(Path.home() / ".codex") == FILES.NATIVE_CONFIGURATION
    assert not (Path.home() / ".codex").exists()


@pytest.mark.parametrize(
    ("exit_code", "stderr", "expected"),
    [
        (1, b"Warning: could not add CLI aliases to PATH\nNot logged in\n", FILES.SIGNED_OUT),
        (1, b"Not logged in\nError loading configuration\n", FILES.UNAVAILABLE),
        (1, b"Error loading configuration: Not logged in\n", FILES.UNAVAILABLE),
        (2, b"Not logged in\n", FILES.UNAVAILABLE),
    ],
)
def test_native_status_uses_exit_code_and_last_line(
    exit_code: int, stderr: bytes, expected: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(["codex"], exit_code, b"", stderr)

    monkeypatch.setattr(FILES.subprocess, "run", run)
    assert FILES.native_status() == expected


def test_install_between_different_filesystems(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = Path("/dev/shm")  # noqa: S108 - parent of a private temporary directory on another mount
    if not os.access(staging, os.W_OK) or staging.stat().st_dev == tmp_path.stat().st_dev:
        pytest.skip("needs a writable shared memory mount on another filesystem")
    original = auth(LOCAL_TOKENS)
    remote = tmp_path / ".codex"
    statuses = iter([FILES.SIGNED_OUT, FILES.SIGNED_OUT, FILES.SIGNED_IN])
    monkeypatch.setattr(FILES, "native_status", lambda: next(statuses))
    with TemporaryDirectory(prefix="qoqpit-codex-test-", dir=staging) as stage:
        source = write_auth(Path(stage), original)
        assert source.stat().st_dev != tmp_path.stat().st_dev
        assert FILES.install(source, remote) == FILES.SIGNED_IN
        assert source.read_bytes() == original
    assert (remote / "auth.json").read_bytes() == original
    assert stat.S_IMODE((remote / "auth.json").stat().st_mode) == 0o600
    assert list(remote.iterdir()) == [remote / "auth.json"]

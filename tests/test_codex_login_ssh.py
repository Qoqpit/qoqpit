"""Use only file-backed and simulated native logins on the owned loopback host."""

import asyncio
import json
import os
import stat
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import CommandResult, Place
from tests.codex import stand_in
from tests.codex_login import LOCAL_TOKENS, REMOTE_TOKENS, auth, write_auth
from tests.sessions import CHANGED, received
from tests.ssh_place import Computer, computer, connected, force_shell
from tests.test_ssh_place import conversation, get_session

pytestmark = pytest.mark.anyio
PARAMS = {"harness": "codex", "place": "ssh-test", "folder": "."}
CUSTOM_PROVIDER = (
    'model_provider = "another-provider"\n'
    "[model_providers.another-provider]\n"
    'env_key = "QOQPIT_FIXTURE_PROVIDER_KEY"\n'
)
PROVIDER_FIXTURE = "QOQPIT_FIXTURE_PROVIDER_KEY=invented-native-provider-signal"


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        stand_in(machine.bin)
        yield machine


async def start(kernel: Kernel) -> dict[str, Any]:
    session: dict[str, Any] = await kernel.call("kernel.sessions.create", PARAMS)
    await get_session(kernel, session["id"], "idle")
    await conversation(kernel, session["id"], "first answer")
    return session


def pending_logins(remote: Computer) -> list[Path]:
    return list(remote.home.glob(".local/share/qoqpit/ssh/*/launches/*-login"))


def during_install(
    monkeypatch: pytest.MonkeyPatch, place: Place, callback: Callable[[Path], None]
) -> None:
    run = place.run

    async def watch(
        argv: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if argv[-1].endswith("/auth.json"):
            await asyncio.to_thread(callback, Path(argv[-1]))
        return await run(argv, time_limit, folder)

    monkeypatch.setattr(place, "run", watch)


def process_data(remote: Computer, id: str, pid: int) -> list[str]:
    tmux = remote.tmux
    return [
        tmux("list-panes", "-t", f"={id}:", "-F", "#{pane_start_command}"),
        tmux("capture-pane", "-p", "-t", f"={id}:"),
        tmux("show-environment", "-t", f"={id}"),
        *(Path(f"/proc/{pid}/{name}").read_text() for name in ("cmdline", "environ")),
    ]


async def test_the_file_is_installed_once_and_its_tokens_stay_out_of_launch_data(
    remote: Computer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    content = auth(LOCAL_TOKENS)
    write_auth(Path.home(), content)
    data = tmp_path / "kernel"
    checked: list[Path] = []
    force_shell(
        tmp_path / "forced",
        remote.home,
        f"{remote.bin}:{os.defpath}",
        "QOQPIT_FIXTURE_LOGIN_WARNING=1",
    )

    def private(path: Path) -> None:
        checked.append(path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

    async with connected(data, remote) as (kernel, place):
        during_install(monkeypatch, place, private)
        connection = Connection()
        kernel.events.subscribe(connection, [CHANGED], None)
        session = await start(kernel)
        native = remote.home / ".codex" / "auth.json"
        assert checked
        assert not pending_logins(remote)
        assert native.read_bytes() == content
        assert stat.S_IMODE(native.stat().st_mode) == 0o600
        (terminal,) = await place.terminals()
        assert terminal.pid is not None
        process = await asyncio.to_thread(process_data, remote, session["id"], terminal.pid)
        chat = await kernel.call("kernel.sessions.chat", {"id": session["id"]})
        evidence = json.dumps([session, chat, received(connection), process, caplog.text])
        evidence += (data / "sessions.json").read_text() + remote.log.read_text()
        await kernel.call("kernel.sessions.end", {"id": session["id"]})
        assert all(token not in evidence for token in LOCAL_TOKENS)
        assert native.read_bytes() == content
        assert not pending_logins(remote)


async def test_bad_codex_home_configuration_refuses_launch(
    remote: Computer, tmp_path: Path
) -> None:
    write_auth(Path.home(), auth(LOCAL_TOKENS))
    absent = remote.home / "other-account"
    force_shell(
        tmp_path / "forced", remote.home, f"{remote.bin}:{os.defpath}", f"CODEX_HOME={absent}"
    )
    async with connected(tmp_path / "kernel", remote) as (kernel, _):
        with pytest.raises(RpcError) as failure:
            await kernel.call("kernel.sessions.create", PARAMS)
        assert "could not check whether Codex is signed in" in failure.value.data["reason"]
        assert not absent.exists()
        assert not (remote.home / ".codex").exists()
        assert not pending_logins(remote)


@pytest.mark.parametrize("concurrent", [False, True])
async def test_native_login_keeps_its_bytes_even_when_it_appears_during_setup(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, concurrent: bool
) -> None:
    write_auth(Path.home(), auth(LOCAL_TOKENS))
    own = auth(REMOTE_TOKENS)

    def existing(_stage: Path) -> None:
        write_auth(remote.home, own)

    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        if concurrent:
            during_install(monkeypatch, place, existing)
        else:
            write_auth(remote.home, own)
        await start(kernel)
        assert (remote.home / ".codex" / "auth.json").read_bytes() == own
        assert not pending_logins(remote)


@pytest.mark.parametrize("concurrent", [False, True])
async def test_custom_provider_starts_even_though_native_login_status_is_signed_out(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, concurrent: bool
) -> None:
    write_auth(Path.home(), auth(LOCAL_TOKENS))
    config = remote.home / ".codex" / "config.toml"
    force_shell(tmp_path / "forced", remote.home, f"{remote.bin}:{os.defpath}", PROVIDER_FIXTURE)

    def set_provider(_stage: Path) -> None:
        config.parent.mkdir(mode=0o700, exist_ok=True)
        config.write_text(CUSTOM_PROVIDER)

    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        if concurrent:
            during_install(monkeypatch, place, set_provider)
        else:
            set_provider(config)
        await start(kernel)
        status = await place.run(("codex", "login", "status"), 5, str(remote.home))
        assert status.exit_code == 1
        assert status.stderr.strip() == b"Not logged in"
        assert config.read_text() == CUSTOM_PROVIDER
        assert not config.with_name("auth.json").exists()
        assert not pending_logins(remote)


async def test_a_separate_codex_home_is_left_alone(remote: Computer, tmp_path: Path) -> None:
    write_auth(Path.home(), auth(LOCAL_TOKENS))
    separate = remote.home / "other-account"
    separate.mkdir()
    (separate / "config.toml").write_text(CUSTOM_PROVIDER)
    force_shell(
        tmp_path / "forced",
        remote.home,
        f"{remote.bin}:{os.defpath}",
        f"CODEX_HOME={separate}",
        PROVIDER_FIXTURE,
    )
    async with connected(tmp_path / "kernel", remote) as (kernel, _):
        await start(kernel)
        assert not (remote.home / ".codex").exists()
        assert not (separate / "auth.json").exists()
        assert (separate / "config.toml").read_text() == CUSTOM_PROVIDER
        assert (separate / "sessions").is_dir()
        assert not pending_logins(remote)


async def test_a_keyring_login_starts_through_its_native_path(
    remote: Computer, tmp_path: Path
) -> None:
    write_auth(Path.home(), auth(LOCAL_TOKENS))
    config = remote.home / ".codex" / "config.toml"
    config.parent.mkdir(mode=0o700)
    config.write_text('cli_auth_credentials_store = "keyring"')
    (config.parent / "keyring.fixture").touch()
    async with connected(tmp_path / "kernel", remote) as (kernel, _):
        await start(kernel)
        assert not config.with_name("auth.json").exists()
        assert not pending_logins(remote)


async def test_an_empty_keyring_reports_that_a_login_cannot_be_carried(
    remote: Computer, tmp_path: Path
) -> None:
    write_auth(Path.home(), auth(LOCAL_TOKENS))
    config = remote.home / ".codex" / "config.toml"
    config.parent.mkdir(mode=0o700)
    config.write_text('cli_auth_credentials_store = "keyring"')
    async with connected(tmp_path / "kernel", remote) as (kernel, _):
        with pytest.raises(RpcError) as failure:
            await kernel.call("kernel.sessions.create", PARAMS)
        assert "cannot receive a carried login" in failure.value.data["reason"]
        assert not config.with_name("auth.json").exists()
        assert not pending_logins(remote)


async def test_carrying_off_refuses_without_writing(remote: Computer, tmp_path: Path) -> None:
    write_auth(Path.home(), auth(LOCAL_TOKENS))
    async with connected(tmp_path / "kernel", remote) as (kernel, _):
        await kernel.settings.write("kernel.carryCredentials", value=False)
        with pytest.raises(RpcError) as failure:
            await kernel.call("kernel.sessions.create", PARAMS)
        reason = failure.value.data["reason"]
        assert "not signed in in SSH test and carrying logins is disabled" in reason
        assert not (remote.home / ".codex").exists()
        assert not pending_logins(remote)


async def test_a_refreshed_native_file_is_reused(remote: Computer, tmp_path: Path) -> None:
    original = auth(LOCAL_TOKENS)
    source = write_auth(Path.home(), original)
    async with connected(tmp_path / "kernel", remote) as (kernel, _):
        first = await start(kernel)
        await kernel.call("kernel.sessions.end", {"id": first["id"]})
        refreshed = auth(REMOTE_TOKENS)
        native = write_auth(remote.home, refreshed)
        await start(kernel)
        assert source.read_bytes() == original
        assert native.read_bytes() == refreshed
        assert not pending_logins(remote)


async def test_missing_local_file_refuses_without_staging(remote: Computer, tmp_path: Path) -> None:
    async with connected(tmp_path / "kernel", remote) as (kernel, _):
        with pytest.raises(RpcError) as failure:
            await kernel.call("kernel.sessions.create", PARAMS)
        assert (
            "no portable file-based ChatGPT login on this computer" in failure.value.data["reason"]
        )
        assert not pending_logins(remote)

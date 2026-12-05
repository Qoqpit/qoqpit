"""Exercise authentication at the real private SSH boundary with two stand-ins."""

import asyncio
import json
import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import Place, TerminalInfo, TerminalSpec
from qoqpit.kernel.session_logins import login_folder
from tests import claude_stand_in as claude
from tests import copilot_stand_in as copilot
from tests.sessions import received
from tests.ssh_place import Computer, computer, connected
from tests.test_ssh_place import conversation, get_session, stand_in

pytestmark = pytest.mark.anyio


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


@pytest.fixture(params=["claude", "copilot"])
def fixture(request: pytest.FixtureRequest, remote: Computer) -> tuple[str, str, Path, bytes, Path]:
    fixture = claude if request.param == "claude" else copilot
    if fixture is claude:
        stand_in(remote)
    else:
        copilot.stand_in(remote.bin)
    (remote.home / f".require-{request.param}-login").touch()
    return (
        fixture.LOGIN_VARIABLE,
        fixture.LOGIN_SIGNAL,
        remote.home / fixture.LOGIN_FILE,
        fixture.SAVED_LOGIN,
        remote.home / f".{request.param}-test-identity",
    )


async def start(kernel: Kernel, key: str) -> dict[str, Any]:
    created: dict[str, Any] = await kernel.call(
        "kernel.sessions.create",
        {
            "place": "ssh-test",
            "harness": "claude-code" if key.startswith("CLAUDE") else "copilot",
            "folder": ".",
        },
    )
    return created


def saved_login(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(0o600)


def intercept_start(
    monkeypatch: pytest.MonkeyPatch,
    place: Place,
    remote: Computer,
    callback: Callable[[Path], None],
) -> None:
    start_terminal = place.start

    def prepared(name: str) -> Path:
        return next(remote.home.glob(f".local/share/qoqpit/ssh/*/launches/{login_folder(name)}"))

    async def watch(spec: TerminalSpec) -> TerminalInfo:
        await asyncio.to_thread(lambda: callback(prepared(spec.name)))
        return await start_terminal(spec)

    monkeypatch.setattr(place, "start", watch)


async def test_carries_a_login_privately_and_reaches_the_first_answer(
    remote: Computer,
    fixture: tuple[str, str, Path, bytes, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    key, token, native, _, identity = fixture
    monkeypatch.setenv(key, token)
    root = tmp_path / "kernel"
    staged: list[Path] = []

    def verify(path: Path) -> None:
        staged.append(path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
        assert stat.S_IMODE((path / "login.json").stat().st_mode) == 0o600

    async with connected(root, remote) as (kernel, place):
        intercept_start(monkeypatch, place, remote, verify)
        connection = Connection()
        kernel.events.subscribe(connection, ["kernel.sessions.changed"], None)
        session = await start(kernel, key)
        await get_session(kernel, session["id"], "idle")
        await conversation(kernel, session["id"], "first answer")
        events = received(connection)
        assert events
        chat = await kernel.call("kernel.sessions.chat", {"id": session["id"]})
        target = f"={session['id']}:"
        pid = remote.tmux("list-panes", "-t", target, "-F", "#{pane_pid}")
        assert pid.isdecimal()
        command = await asyncio.to_thread(Path(f"/proc/{pid}/cmdline").read_bytes)
        screen = remote.tmux("capture-pane", "-p", "-t", target)
        tmux_env = remote.tmux("show-environment", "-t", f"={session['id']}")
        evidence = json.dumps([session, events, chat, screen, tmux_env, caplog.text]).encode()
        assert token.encode() not in evidence + command + (root / "sessions.json").read_bytes()
        assert token.encode() not in remote.log.read_bytes()
        assert identity.read_text() == "carried"
        assert not native.exists()
        assert staged
        assert not (staged[0] / "login.json").exists()


@pytest.mark.parametrize("concurrent", [False, True])
async def test_uses_the_far_side_login_including_one_saved_during_setup(
    remote: Computer,
    fixture: tuple[str, str, Path, bytes, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    concurrent: bool,
) -> None:
    key, token, native, content, identity = fixture
    monkeypatch.setenv(key, token)

    def save(_path: Path) -> None:
        saved_login(native, content)

    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        if concurrent:
            intercept_start(monkeypatch, place, remote, save)
        else:
            saved_login(native, content)
        session = await start(kernel, key)
        await get_session(kernel, session["id"], "idle")
        await conversation(kernel, session["id"], "existing login")
        assert native.read_bytes() == content
        assert stat.S_IMODE(native.stat().st_mode) == 0o600
        assert identity.read_text() == "saved"


@pytest.mark.parametrize("condition", ["disabled", "missing", "ambiguous"])
async def test_refuses_start_with_a_clear_reason(
    remote: Computer,
    fixture: tuple[str, str, Path, bytes, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    condition: str,
) -> None:
    key, token, native, _, identity = fixture
    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        if condition == "disabled":
            await kernel.settings.write("kernel.carryCredentials", value=False)
            monkeypatch.setenv(key, token)
            reason = "carrying logins is disabled"
        elif condition == "ambiguous":
            saved_login(native, b"cannot determine its state")
            monkeypatch.setenv(key, token)
            reason = "could not check whether"
        else:
            reason = "no portable login on this computer"
        with pytest.raises(RpcError) as failure:
            await start(kernel, key)
        assert reason in failure.value.data["reason"]
        assert not await place.terminals()
        assert not identity.exists()
        assert not list(remote.home.glob(".local/share/qoqpit/ssh/*/launches/*-login"))

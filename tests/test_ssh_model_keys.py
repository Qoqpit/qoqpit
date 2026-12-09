"""Use the endpoint source with an invented key on the owned loopback SSH computer."""

import asyncio
import base64
import hashlib
import json
import os
import shlex
import shutil
import signal
import stat
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import Place, PlaceError, TerminalExistsError, TerminalSpec
from qoqpit.testing.place_reading import read_until
from tests import copilot_stand_in
from tests.model_sources import KEY, configure_endpoint
from tests.sessions import CHANGED, received
from tests.ssh_place import Computer, computer, connected, force_shell, script
from tests.test_endpoint_source import in_any_file
from tests.test_ssh_place import get_session, stand_in, wait_for_place, worker_pid

pytestmark = pytest.mark.anyio
ADDRESS = "http://127.0.0.1:9/synthetic/v1"
PARAMS = {"harness": "claude-code", "place": "ssh-test", "folder": ".", "source": "endpoint"}
KEY_DIGEST = hashlib.sha256(KEY.encode()).hexdigest()


@dataclass(frozen=True)
class Remote:
    machine: Computer
    scratch: Path
    data: Path


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Remote]:
    ssh = shutil.which("ssh", path=os.defpath)
    assert ssh is not None, "the SSH key fixture requires the system OpenSSH client"
    assert not Path(ssh).stat().st_mode & (stat.S_ISUID | stat.S_ISGID)
    with (
        TemporaryDirectory(prefix="qoqpit-task35-") as short,
        computer(tmp_path, monkeypatch, ssh_client=ssh) as machine,
    ):
        scratch = Path(short)
        force_shell(
            tmp_path / "forced", machine.home, f"{machine.bin}:{os.defpath}", f"TMPDIR={scratch}"
        )
        stand_in(machine)
        yield Remote(machine, scratch, tmp_path / "kernel")


def assert_private(remote: Remote, session: str, pid: int, transport_pids: tuple[int, ...]) -> None:
    target = f"={session}:"
    tmux = remote.machine.tmux
    command = tmux("list-panes", "-t", target, "-F", "#{pane_start_command}")
    assert "handover.sock" in command
    assert KEY not in command
    arguments = shlex.split(command)
    if len(arguments) == 1:
        arguments = shlex.split(arguments[0])
    public = base64.b64decode(arguments[-2])
    assert KEY.encode() not in public
    assert b"QOQPIT_TEST_KEY" not in public
    assert not Path(arguments[-1]).exists()
    assert KEY not in tmux("show-environment", "-g")
    assert KEY not in tmux("show-environment", "-t", f"={session}")
    assert KEY not in tmux("capture-pane", "-p", "-t", target)
    for process in (pid, *transport_pids):
        assert KEY.encode() not in Path(f"/proc/{process}/cmdline").read_bytes()
        environment = Path(f"/proc/{process}/environ").read_bytes()
        assert (KEY.encode() in environment) == (process == pid)
    assert KEY.encode() not in remote.machine.log.read_bytes()
    assert not list(remote.scratch.iterdir())
    assert not in_any_file(remote.machine.home, KEY)
    assert not in_any_file(remote.data, KEY)


async def verify_private(place: Place, remote: Remote, session: str, pid: int) -> None:
    ssh: Any = place
    terminal_server = int(remote.machine.tmux("display-message", "-p", "#{pid}"))
    transport_pids = (ssh.transport.process.pid, await worker_pid(place), terminal_server)
    await asyncio.to_thread(assert_private, remote, session, pid, transport_pids)


async def verify_other_harness(kernel: Kernel, place: Place, phase: str) -> None:
    other = await kernel.call(
        "kernel.sessions.create", PARAMS | {"harness": "copilot", "source": "own"}
    )
    assert other["source"] == "own"
    name = other["terminal"]
    assert isinstance(name, str)
    async with place.attach(name) as view:
        await read_until(view, copilot_stand_in.IDLE)
    terminal = next(term for term in await place.terminals() if term.name == name)
    assert terminal.pid is not None
    environment = Path(f"/proc/{terminal.pid}/environ")
    received_key = KEY.encode() in await asyncio.to_thread(environment.read_bytes)
    assert not received_key, f"the endpoint key reached the other harness during {phase}"
    await kernel.call("kernel.sessions.end", {"id": other["id"]})


async def test_the_endpoint_key_reaches_only_its_harness_at_start_and_resume(
    remote: Remote, caplog: pytest.LogCaptureFixture
) -> None:
    copilot_stand_in.stand_in(remote.machine.bin)
    async with connected(remote.data, remote.machine) as (kernel, place):
        connection = Connection()
        kernel.events.subscribe(connection, [CHANGED, "kernel.settings.changed"], None)
        await configure_endpoint(kernel, ADDRESS, harnesses="claude-code")
        listing = await model_sources(kernel)
        assert listing["usable"] is True
        started = await kernel.call("kernel.sessions.create", PARAMS)
        session = started["id"]
        async with place.attach(session) as view:
            await read_until(view, ">")
        (first,) = await place.terminals()
        assert first.pid is not None
        assert (remote.machine.home / "model-key-started").read_text() == KEY_DIGEST
        await verify_private(place, remote, session, first.pid)
        await verify_other_harness(kernel, place, "start")

        os.kill(await worker_pid(place), signal.SIGTERM)
        await wait_for_place(place, reachable=False)
        os.kill(first.pid, signal.SIGTERM)
        await wait_for_place(place, reachable=True)
        await get_session(kernel, session, "interrupted")
        resumed = await kernel.call("kernel.sessions.resume", {"id": session})
        async with place.attach(session) as view:
            await read_until(view, ">")
        (second,) = await place.terminals()
        assert second.pid is not None
        assert second.pid != first.pid
        assert resumed["conversation"] == started["conversation"]
        assert (remote.machine.home / "model-key-resumed").read_text() == KEY_DIGEST
        await verify_private(place, remote, session, second.pid)
        await verify_other_harness(kernel, place, "resume")
        settings = await kernel.call("kernel.settings.list")
        chat = await kernel.call("kernel.sessions.chat", {"id": session})
        ended = await kernel.call("kernel.sessions.end", {"id": session})
        assert KEY not in json.dumps(
            [started, listing, resumed, ended, received(connection), settings, chat]
        )
        assert KEY not in caplog.text
        assert not in_any_file(remote.machine.home, KEY)
        assert not list(remote.scratch.iterdir())


async def model_sources(kernel: Kernel) -> dict[str, object]:
    listing = await kernel.call(
        "kernel.modelSources.list", {"harness": PARAMS["harness"], "place": PARAMS["place"]}
    )
    return next(source for source in listing["sources"] if source["id"] == "endpoint")


async def test_the_switch_blocks_the_remote_key_and_the_native_path_still_starts(
    remote: Remote,
) -> None:
    async with connected(remote.data, remote.machine) as (kernel, place):
        await configure_endpoint(kernel, ADDRESS, harnesses="claude-code")
        await kernel.settings.write("kernel.carryCredentials", value=False)
        source = await model_sources(kernel)
        assert source["usable"] is False
        with pytest.raises(RpcError) as failure:
            await kernel.call("kernel.sessions.create", PARAMS)
        assert source["reason"] == "the Carry credentials to other computers setting is off"
        assert source["reason"] in failure.value.data["reason"]
        assert not await place.terminals()
        own = await kernel.call("kernel.sessions.create", PARAMS | {"source": "own"})
        await get_session(kernel, own["id"], "idle")
        assert not (remote.machine.home / "model-key-started").exists()
        assert not list(remote.scratch.iterdir())


def block_handover(machine: Computer) -> None:
    """Make tmux start a quiet stand-in that never connects to the private socket."""
    executable = shutil.which("tmux")
    assert executable is not None
    command = (
        "import os,sys; p,*a=sys.argv[1:]; "
        "os.execv(p,[p, *('exec sleep 30' if 'handover.sock' in x else x for x in a)])"
    )
    call = shlex.join([sys.executable, "-I", "-c", command, executable])
    script(machine.bin / "tmux", f'exec {call} "$@"')


async def socket_path(remote: Remote) -> Path:
    async with asyncio.timeout(5):
        while True:
            sockets = list(remote.scratch.glob("*/handover.sock"))
            if sockets:
                return sockets[0]
            await asyncio.sleep(0.02)


async def wait_for_cleanup(place: Place, remote: Remote) -> None:
    async with asyncio.timeout(5):
        while True:
            if not list(remote.scratch.iterdir()) and not await place.terminals():
                return
            await asyncio.sleep(0.03)


@pytest.mark.parametrize("cancelled", [False, True], ids=["timeout", "cancellation"])
async def test_a_failed_or_cancelled_private_handover_cleans_its_socket(
    remote: Remote, *, cancelled: bool
) -> None:
    block_handover(remote.machine)
    async with connected(remote.data, remote.machine) as (_, place):
        request = asyncio.create_task(
            place.start(TerminalSpec("private", ("cat",), secrets={"MODEL_KEY": KEY}))
        )
        try:
            path = await socket_path(remote)
            assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            if cancelled:
                request.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await request
            else:
                with pytest.raises(
                    PlaceError, match="did not take its private environment in time"
                ):
                    async with asyncio.timeout(7):
                        await request
            await wait_for_cleanup(place, remote)
        finally:
            if not request.done():
                request.cancel()
                await asyncio.gather(request, return_exceptions=True)


async def test_the_socket_releases_nothing_to_a_different_process(remote: Remote) -> None:
    block_handover(remote.machine)
    async with connected(remote.data, remote.machine) as (_, place):
        request = asyncio.create_task(
            place.start(TerminalSpec("private", ("cat",), secrets={"MODEL_KEY": KEY}))
        )
        try:
            path = await socket_path(remote)
            reader, writer = await asyncio.open_unix_connection(str(path))
            try:
                with pytest.raises(PlaceError, match="did not reach the harness process"):
                    await request
                assert await reader.read() == b""
            finally:
                writer.close()
                await writer.wait_closed()
            await wait_for_cleanup(place, remote)
        finally:
            if not request.done():
                request.cancel()
                await asyncio.gather(request, return_exceptions=True)


async def test_an_ssh_worker_without_peer_checks_does_not_get_a_key(
    remote: Remote, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with connected(remote.data, remote.machine) as (_, place):
        ssh: Any = place
        transport = await ssh.connect()
        unsupported = asyncio.get_running_loop().create_future()
        unsupported.set_result(False)
        monkeypatch.setattr(transport, "ready", unsupported)
        with pytest.raises(PlaceError, match="cannot verify a private launch socket's peer"):
            await place.start(TerminalSpec("private", ("cat",), secrets={"MODEL_KEY": KEY}))
        assert not await place.terminals()
        assert not list(remote.scratch.iterdir())
        native = await place.start(TerminalSpec("native", ("cat",)))
        assert native.alive


async def test_a_failed_private_start_leaves_the_existing_terminal_alone(remote: Remote) -> None:
    async with connected(remote.data, remote.machine) as (_, place):
        kept = await place.start(TerminalSpec("kept", ("cat",)))
        with pytest.raises(TerminalExistsError, match="kept"):
            await place.start(TerminalSpec("kept", ("cat",), secrets={"MODEL_KEY": KEY}))
        assert await place.terminals() == [kept]
        assert not list(remote.scratch.iterdir())

"""Lost replies and pipe failure once an SSH worker has reported ready."""

import asyncio
import base64
import os
import shutil
import signal
import socket
import subprocess
import sys
from collections.abc import AsyncGenerator, Iterator
from contextlib import AsyncExitStack, aclosing, contextmanager, suppress
from pathlib import Path

import pytest

from qoqpit.kernel import ssh_place
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.rpc import answer
from qoqpit.kernel.api.table import INPUT_UNCERTAIN, REFUSED, Caller, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import (
    PLACES,
    PlaceState,
    PlaceUnreachableError,
    TerminalNotFoundError,
    TerminalSpec,
)
from qoqpit.kernel.ssh_place import CONNECT, SshEndpoint, SshPlace
from qoqpit.kernel.ssh_transport import Transport
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.place_reading import read_until
from tests import ssh_place as disposable
from tests.kernel import free_listener
from tests.ona_place import NEW, PROVIDER, configured
from tests.sessions import IN_A_TERMINAL, listed, refusal
from tests.ssh_place import ALIAS, Computer, computer, connected, script
from tests.test_terminals import outputs, texts

pytestmark = pytest.mark.anyio
WORKER = """import os, sys, time
sys.stdin.buffer.readline()
print('[0,"ok",true]', flush=True)
if sys.argv[1] == 'blocked':
    time.sleep(20)
sys.stdin.buffer.readline()
if sys.argv[1] == 'eof':
    os.close(1)
sys.stdin.buffer.read()
"""


@pytest.mark.parametrize(("limit", "reachable"), [(0.01, False), (1.0, True)])
async def test_endpoint_limits_the_handshake_separately_from_the_watchdog(
    limit: float, *, reachable: bool
) -> None:
    worker = (
        "import sys, time; sys.stdin.buffer.readline(); time.sleep(0.12); "
        "print('[0,\"ok\",true]', flush=True); sys.stdin.buffer.read()"
    )
    endpoint = SshEndpoint(
        "ssh-test", "Test", "test", (sys.executable, "-c", worker), connect_timeout=limit
    )
    place = SshPlace(endpoint, b"\n", lambda *_: None)
    try:
        state = await place.state()
        assert state.reachable is reachable
        if not reachable:
            assert state.reason == "the SSH computer timed out during connection"
    finally:
        await place.close()


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("silent", "the SSH worker did not answer a ping"),
        ("eof", "the SSH connection closed"),
        ("blocked", "the SSH worker did not answer a ping"),
    ],
)
async def test_lost_worker_replies_fail_pending_requests_even_while_following(
    monkeypatch: pytest.MonkeyPatch, mode: str, reason: str
) -> None:
    monkeypatch.setattr(ssh_place, "PING_INTERVAL", 0.06, raising=False)
    monkeypatch.setattr(ssh_place, "PING_TIMEOUT", 0.08, raising=False)
    unavailable = asyncio.Event()
    kernel = Kernel()

    def report(id: str, state: PlaceState) -> None:
        kernel.place_changed(id, state)
        if not state.reachable:
            unavailable.set()

    endpoint = SshEndpoint("ssh-test", "Test", "test", (sys.executable, "-c", WORKER, mode))
    place = SshPlace(endpoint, b"\n", report)
    kernel.contributions.add(PLACES, "test", place)

    try:
        assert (await place.state()).reachable
        transport = place.transport
        assert transport is not None
        follower = place.follow("fixture.log")
        assert isinstance(follower, AsyncGenerator)
        async with aclosing(follower) as lines:
            following = asyncio.ensure_future(anext(lines))
            argv = ["true", "x" * (1 << 20)] if mode == "blocked" else ["true"]
            command = asyncio.create_task(place.run(argv, 10))
            try:
                async with asyncio.timeout(0.65):
                    await unavailable.wait()
                    with pytest.raises(PlaceUnreachableError, match=reason):
                        await command
                    listed = (await kernel.call("kernel.terminals.list"))["places"]
                    entry = next(place for place in listed if place["id"] == "ssh-test")
                    assert not entry["reachable"]
                    assert entry["reason"] == reason
            finally:
                following.cancel()
                command.cancel()
                await asyncio.gather(following, command, return_exceptions=True)
    finally:
        await place.close()
    assert place.transport is None
    assert transport.process.returncode is not None
    assert (transport.process.returncode == 0) is (mode != "blocked")
    assert transport.reader.done()
    assert transport.stderr.done()


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


def test_only_clients_of_the_test_sshd_count_as_its_connections(remote: Computer) -> None:
    with socket.create_server(("127.0.0.1", 0)) as other, socket.socket() as stranger:
        stranger.bind(("127.0.0.2", remote.port))
        stranger.connect(other.getsockname())
        with other.accept()[0]:
            assert remote.connections() == 0


def test_the_test_sshd_takes_another_port_when_another_test_took_its_free_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with socket.create_server(("127.0.0.1", 0)) as other:
        taken = [other.getsockname()[1]]

        @contextmanager
        def taken_first() -> Iterator[tuple[socket.socket, int]]:
            """The first port chosen is bound again before the sshd binds it."""
            if taken:
                yield other, taken.pop()
            else:
                with free_listener() as chosen:
                    yield chosen

        monkeypatch.setattr(disposable, "free_listener", taken_first)
        with computer(tmp_path, monkeypatch) as machine:
            assert machine.port != other.getsockname()[1]
            ssh = shutil.which("ssh")
            assert ssh is not None
            reached = subprocess.run(
                [ssh, ALIAS, "echo", "reached"], capture_output=True, timeout=10, check=True
            )
            assert reached.stdout == b"reached\n"


async def test_a_harness_installed_in_local_bin_starts_over_ssh(
    remote: Computer, tmp_path: Path
) -> None:
    bin_folder = remote.home / ".local" / "bin"
    bin_folder.mkdir(parents=True)
    script(bin_folder / "qoqpit-test-harness", "printf 'ready from local bin\\n'\nexec cat")
    async with connected(tmp_path / "kernel", remote) as (_, place):
        await place.start(TerminalSpec("harness", ["qoqpit-test-harness"]))
        async with place.attach("harness") as attachment:
            await read_until(attachment, "ready from local bin")


async def test_a_terminal_ended_twice_is_gone_while_tmux_outlives_its_last_session(
    remote: Computer, tmp_path: Path
) -> None:
    async with connected(tmp_path / "kernel", remote) as (_, place):
        await place.start(TerminalSpec("twice", ["cat"]))
        await asyncio.to_thread(remote.tmux, "set-option", "-g", "exit-empty", "off")
        server = await asyncio.to_thread(remote.tmux, "display-message", "-p", "#{pid}")
        await place.end("twice")

        with pytest.raises(TerminalNotFoundError):
            await place.end("twice")
        assert await asyncio.to_thread(remote.tmux, "list-sessions") == ""
        assert await asyncio.to_thread(remote.tmux, "display-message", "-p", "#{pid}") == server


async def test_a_worker_whose_tmux_has_no_socket_or_no_session_lists_no_terminals(
    remote: Computer, tmp_path: Path
) -> None:
    async with connected(tmp_path / "kernel", remote) as (_, place):
        assert not list(remote.home.glob(".local/share/qoqpit/ssh/*/tmux.sock"))
        assert await place.terminals() == []
        await place.start(TerminalSpec("listed", ["cat"]))
        await asyncio.to_thread(remote.tmux, "set-option", "-g", "exit-empty", "off")
        await place.end("listed")

        assert await place.terminals() == []
        assert await asyncio.to_thread(remote.tmux, "list-sessions") == ""
        assert await asyncio.to_thread(remote.tmux, "display-message", "-p", "#{pid}")


async def test_start_creates_a_nested_folder_on_the_selected_ssh_computer(
    remote: Computer, tmp_path: Path
) -> None:
    workspace = tmp_path / "configured SSH workspace"
    workspace.mkdir()
    async with connected(tmp_path / "kernel", remote, starting_folder=workspace) as (kernel, place):
        harness = FakeHarness(capabilities=IN_A_TERMINAL)
        harness.program = ["sh", "-c", "pwd -P > cwd.txt && echo 'Folder ready'; exec cat"]
        kernel.contributions.add(HARNESSES, "test", harness)
        params = {
            "harness": "fake",
            "place": place.id,
            "folder": "new project/nested",
            "operationKey": "new-remote-folder",
        }
        folder = workspace / "new project" / "nested"
        assert not folder.exists()

        started = await kernel.call("kernel.sessions.create", params)
        assert folder.is_dir()
        assert not (remote.home / "new project").exists()
        async with place.attach(started["terminal"]) as attachment:
            await read_until(attachment, "Folder ready")
        assert (folder / "cwd.txt").read_text().strip() == str(folder.resolve())

        repeated = await kernel.call("kernel.sessions.create", params)
        assert repeated["id"] == started["id"]
        assert [row["id"] for row in await listed(kernel)] == [started["id"]]
        terminals = (await kernel.call("kernel.terminals.list"))["terminals"]
        assert [row["name"] for row in terminals] == [started["terminal"]]


@pytest.mark.parametrize("kind", ["ssh", "ona"])
async def test_a_missing_remote_program_keeps_the_existing_start_refusal(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with AsyncExitStack() as stack:
        if kind == "ona":
            ona = await stack.enter_async_context(configured(tmp_path / "ona", remote, monkeypatch))
            kernel = ona.kernel
            await kernel.call("kernel.places.create", {"provider": PROVIDER, "name": "Disposable"})
            ona.change(visible=True, phase="RUNNING")
            await ona.refresh()
            place = ona.place()
        else:
            kernel, place = await stack.enter_async_context(connected(tmp_path / "kernel", remote))
        harness = FakeHarness(capabilities=IN_A_TERMINAL)
        harness.program = ["missing-harness"]
        kernel.contributions.add(HARNESSES, "test", harness)
        params = {
            "harness": "fake",
            "place": place.id,
            "folder": ".",
            "operationKey": "remote-start",
        }
        method = "kernel.sessions.create"
        failed = await refusal(kernel, method, params)
        assert failed.code == REFUSED
        reason = "missing-harness is not installed on the SSH computer"
        assert failed.data["reason"] == f"the result of starting the session is uncertain: {reason}"
        (session,) = await listed(kernel)
        assert (session["id"], session["state"]) == (failed.data["id"], "unknown")
        repeated = await refusal(kernel, method, params)
        assert (repeated.data["id"], repeated.data["operation"]) == (session["id"], "uncertain")
        assert await place.terminals() == []


async def test_ona_passes_ssh_keepalives_and_allows_a_longer_handshake(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        await ona.kernel.call("kernel.places.create", {"provider": PROVIDER, "name": "Disposable"})
        ona.change(visible=True, phase="RUNNING")
        await ona.refresh()
        place = ona.place()
        assert isinstance(place, SshPlace)
        assert place.endpoint.connect_timeout == 20.0
        assert place.endpoint.connect_timeout > CONNECT
        assert (await place.run(["true"], 1)).exit_code == 0
        ssh = next(
            args for args in ona.calls() if args[:4] == ["environment", "ssh", NEW, "--start=false"]
        )
        assert {"-oConnectTimeout=15", "-oServerAliveInterval=5", "-oServerAliveCountMax=3"} <= set(
            ssh[ssh.index("--") + 1 :]
        )
    assert remote.connections() == 0


def freeze_at_input(monkeypatch: pytest.MonkeyPatch, pid: int, token: bytes) -> list[int]:
    send = Transport._send  # noqa: SLF001 - exercise an unconfirmed frame on the real SSH pipe
    written: list[int] = []

    def freeze(transport: Transport, id: int, operation: str, args: tuple[object, ...]) -> None:
        if operation == "input" and token.hex(" ").encode() in base64.b64decode(str(args[1])):
            if not written:
                os.kill(pid, signal.SIGSTOP)
            written.append(transport.process.pid)
        send(transport, id, operation, args)

    monkeypatch.setattr(Transport, "_send", freeze)
    return written


async def wait_for_screen(connection: Connection) -> None:
    async with asyncio.timeout(5):
        while True:
            if any(params["screen"] for params in outputs(texts(await connection.queue.get()))):
                return


async def test_stalled_worker_reports_uncertain_input_without_replaying_it(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ssh_place, "PING_INTERVAL", 0.18)
    monkeypatch.setattr(ssh_place, "PING_TIMEOUT", 1.0)
    monkeypatch.setattr(ssh_place, "RETRY", 1.0)
    token = b"watchdog canary"
    ref = {"name": "typing", "place": "ssh-test"}
    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        await kernel.call("kernel.terminals.start", ref | {"command": ["cat"]})
        result = await place.run(["python3", "-c", "import os; print(os.getppid())"], 2)
        worker = int(result.stdout)
        connection = Connection()
        watch = {"jsonrpc": "2.0", "id": 1, "method": "kernel.terminals.watch", "params": ref}
        assert "error" not in await answer(kernel.table, watch, Caller(connection))
        await wait_for_screen(connection)
        await asyncio.sleep(0.5)
        assert remote.connections() == 1

        written = freeze_at_input(monkeypatch, worker, token)
        try:
            async with asyncio.timeout(4):
                with pytest.raises(RpcError) as failure:
                    await kernel.call(
                        "kernel.terminals.send", ref | {"data": base64.b64encode(token).decode()}
                    )
            assert failure.value.code == INPUT_UNCERTAIN
            assert failure.value.data["reason"] == "tmux did not confirm the input"
            listed = (await kernel.call("kernel.terminals.list"))["places"]
            entry = next(place for place in listed if place["id"] == "ssh-test")
            assert not entry["reachable"]
            assert entry["reason"] == "the SSH worker did not answer a ping"
        finally:
            if written:
                with suppress(ProcessLookupError):
                    os.kill(worker, signal.SIGCONT)

        await wait_for_screen(connection)
        assert remote.log.read_text().count("Accepted publickey") == 2
        assert len(written) == 1
        unwatch = watch | {"id": 2, "method": "kernel.terminals.unwatch"}
        assert "error" not in await answer(kernel.table, unwatch, Caller(connection))
        await kernel.call("kernel.terminals.end", ref)
    assert remote.connections() == 0

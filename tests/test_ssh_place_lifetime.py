"""Demand and idle cleanup over the disposable SSH connection."""

import asyncio
import sys
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel import ssh_bootstrap, ssh_place
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.rpc import answer
from qoqpit.kernel.api.table import Caller
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import Place
from qoqpit.kernel.ssh_place import SshEndpoint, SshPlace, WorkerPlace
from qoqpit.kernel.ssh_transport import Transport
from qoqpit.kernel.terminals import PLACE_WAIT
from tests.ssh_place import Computer, computer, connected

pytestmark = pytest.mark.anyio
TERMINAL = {"place": "ssh-test", "name": "standalone"}
# The worker gives a detaching tmux client 2 s to end, and the place gives its worker 2 s to stop.
RELEASE = 2 + 2


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


def accepted(remote: Computer) -> int:
    return remote.log.read_text().count("Accepted publickey")


async def terminal_watch(kernel: Kernel, caller: Caller, action: str) -> None:
    reply = await answer(
        kernel.table,
        {"jsonrpc": "2.0", "id": 1, "method": f"kernel.terminals.{action}", "params": TERMINAL},
        caller,
    )
    assert "error" not in reply, reply


async def watched(kernel: Kernel, caller: Caller) -> None:
    """Watch the terminal until its first screen arrives, in the time a place has to answer."""
    assert caller.connection is not None
    await terminal_watch(kernel, caller, "watch")
    async with asyncio.timeout(PLACE_WAIT):
        await caller.connection.queue.get()


async def test_shutdown_joins_idle_cleanup_even_if_a_caller_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    eof, release = asyncio.Event(), asyncio.Event()

    class PausedReader(Transport):
        async def _read(self) -> None:
            await super()._read()
            eof.set()
            await release.wait()

    monkeypatch.setattr(ssh_bootstrap, "Transport", PausedReader)
    monkeypatch.setattr(ssh_place, "IDLE", 0.01)
    worker = "import sys; print('[0,\"ok\",true]', flush=True); sys.stdin.buffer.read()"
    place = SshPlace(
        SshEndpoint("test", "Test", "test", (sys.executable, "-c", worker)), b"\n", lambda *_: None
    )
    try:
        async with asyncio.timeout(3):
            assert (await place.state()).reachable
            transport = place.transport
            assert transport is not None
            monitor = place.monitor
            assert monitor is not None
            await eof.wait()
            await anyio.wait_all_tasks_blocked()

            caller = asyncio.create_task(place.close())
            await anyio.wait_all_tasks_blocked()
            assert not caller.done(), "shutdown must wait for idle cleanup"
            caller.cancel()
            with pytest.raises(asyncio.CancelledError):
                await caller

            release.set()
            await asyncio.shield(monitor)
            assert place.transport is None
            (result,) = await asyncio.gather(place.close(), return_exceptions=True)
            assert result is None
            assert transport.process.returncode == 0
            assert transport.reader.result() is None
    finally:
        release.set()
        await asyncio.gather(place.close(), return_exceptions=True)


async def test_after_restart_watching_a_known_name_discovers_the_standalone_terminal(
    remote: Computer, tmp_path: Path
) -> None:
    folder = tmp_path / "kernel"
    async with connected(folder, remote) as (kernel, _):
        started = await kernel.call("kernel.terminals.start", TERMINAL | {"command": ["cat"]})
    assert remote.connections() == 0
    assert accepted(remote) == 1

    restarted = Kernel(folder)
    async with restarted.running():
        listed = await restarted.call("kernel.terminals.list")
        assert any(p["id"] == "ssh-test" and p["reachable"] for p in listed["places"])
        assert started not in listed["terminals"]
        assert accepted(remote) == 1

        watcher = Caller(Connection())
        await terminal_watch(restarted, watcher, "watch")
        assert started in (await restarted.call("kernel.terminals.list"))["terminals"]
        assert accepted(remote) == 2
        await terminal_watch(restarted, watcher, "unwatch")
        await restarted.call("kernel.terminals.end", TERMINAL)
    assert remote.connections() == 0


class Connections:
    """The place's connection attempts, ready workers and noticed drops, on the kernel's clock."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.attempts: list[float] = []
        self.ready: list[Transport] = []
        self.drops: list[float] = []
        open_worker = SshPlace._open  # noqa: SLF001 - observe each attempt where the place makes it
        notice_drop = WorkerPlace._dropped  # noqa: SLF001 - and each drop where it notices it

        async def attempt(place: SshPlace) -> Transport:
            self.attempts.append(asyncio.get_running_loop().time())
            transport = await open_worker(place)
            self.ready.append(transport)
            return transport

        async def dropped(place: WorkerPlace, transport: Transport) -> None:
            self.drops.append(asyncio.get_running_loop().time())
            await notice_drop(place, transport)

        monkeypatch.setattr(SshPlace, "_open", attempt)
        monkeypatch.setattr(WorkerPlace, "_dropped", dropped)

    async def next_ready(self) -> Transport:
        """The next worker, given the longest retry delay and connection time the place allows."""
        count = len(self.ready) + 1
        async with asyncio.timeout(ssh_place.MAX_RETRY + ssh_bootstrap.CONNECT):
            while len(self.ready) < count:  # noqa: ASYNC110 - observe the place's private attempts
                await asyncio.sleep(0.02)
        return self.ready[-1]


@asynccontextmanager
async def demanding(place: Place) -> AsyncIterator[None]:
    async def demand() -> None:
        while True:
            await place.state()
            await asyncio.sleep(0.02)

    task = asyncio.create_task(demand())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_drop_after_ready_increases_retry_delay_until_a_healthy_connection(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ssh_place, "RETRY", 0.15)
    monkeypatch.setattr(ssh_place, "MAX_RETRY", 0.6)
    monkeypatch.setattr(ssh_place, "HEALTHY_FOR", 0.7, raising=False)
    connections = Connections(monkeypatch)
    async with connected(tmp_path / "kernel", remote) as (_, place), demanding(place):
        for healthy in (False, False, False, False, True):
            transport = await connections.next_ready()
            if healthy:
                await asyncio.sleep(ssh_place.HEALTHY_FOR)
            transport.process.kill()
        await connections.next_ready()

    pairs = zip(connections.attempts[1:], connections.drops, strict=True)
    gaps = [attempt - drop for attempt, drop in pairs]
    assert 0.14 <= gaps[0] < 0.45
    assert 0.29 <= gaps[1] < 0.6
    assert all(0.59 <= gap < 0.95 for gap in gaps[2:4])
    assert 0.14 <= gaps[4] < 0.45
    assert remote.connections() == 0


@asynccontextmanager
async def waiting_for_file_line(place: Place, remote_file: Path) -> AsyncIterator[None]:
    await anyio.Path(remote_file).write_text("first\n")
    following = place.follow(str(remote_file), from_start=True)
    assert isinstance(following, AsyncGenerator)
    async with aclosing(following) as lines:
        async with asyncio.timeout(3):
            assert await anext(lines) == b"first\n"
        waiting = asyncio.ensure_future(anext(lines))
        try:
            yield
        finally:
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)


@pytest.mark.parametrize("demand", ["watch", "follow"])
async def test_active_demand_retries_a_dropped_connection_with_backoff(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demand: str
) -> None:
    monkeypatch.setattr(ssh_place, "RETRY", 0.15)
    monkeypatch.setattr(ssh_place, "MAX_RETRY", 0.6)
    connections = Connections(monkeypatch)
    async with connected(tmp_path / "kernel", remote) as (kernel, place), AsyncExitStack() as stack:
        assert isinstance(place, SshPlace)
        if demand == "watch":
            await kernel.call("kernel.terminals.start", TERMINAL | {"command": ["cat"]})
            connection = Connection()
            caller = Caller(connection)
            await terminal_watch(kernel, caller, "watch")
            stack.push_async_callback(terminal_watch, kernel, caller, "unwatch")
            async with asyncio.timeout(3):
                await connection.queue.get()
        else:
            await stack.enter_async_context(
                waiting_for_file_line(place, remote.home / "conversation")
            )

        transport = place.transport
        assert transport is not None
        connections.attempts.clear()
        connections.drops.clear()
        for _ in range(4):
            # The demand alone opens each next worker; each is dropped once it is ready.
            transport.process.kill()
            transport = await connections.next_ready()

    pairs = zip(connections.attempts, connections.drops, strict=True)
    gaps = [attempt - drop for attempt, drop in pairs]
    # The demand asks again at most RETRY after the place refused it.
    assert 0.14 <= gaps[0] < 0.5
    assert 0.29 <= gaps[1] < 0.65
    assert all(0.59 <= gap < 1.05 for gap in gaps[2:])
    assert remote.connections() == 0


async def test_a_follower_holds_the_connection_between_reads(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ssh_place, "IDLE", 0.3, raising=False)
    remote_file = remote.home / "conversation.jsonl"
    remote_file.write_text("first\n")
    async with connected(tmp_path / "kernel", remote) as (_, place):
        # Opening the connection has the place's own limit; the reads below count from it.
        assert (await place.state()).reachable
        following = place.follow(str(remote_file), from_start=True)
        assert isinstance(following, AsyncGenerator)
        async with aclosing(following) as lines:
            async with asyncio.timeout(2):
                assert await anext(lines) == b"first\n"
            await asyncio.sleep(0.5)
            assert remote.connections() == accepted(remote) == 1
        async with asyncio.timeout(2):
            while remote.connections():  # noqa: ASYNC110 - observe the fixture's socket state
                await asyncio.sleep(0.03)


async def test_an_unused_connection_closes_while_listing_and_opens_once_for_two_watchers(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ssh_place, "IDLE", 0.3, raising=False)
    monkeypatch.setattr(ssh_place, "RETRY", 0.1)
    connections = Connections(monkeypatch)
    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        assert isinstance(place, SshPlace)
        started = await kernel.call("kernel.terminals.start", TERMINAL | {"command": ["cat"]})
        first, second = Caller(Connection()), Caller(Connection())
        # The watch holds the ready connection from its first screen on, also past IDLE.
        await watched(kernel, first)
        await asyncio.sleep(ssh_place.IDLE + 0.2)
        assert len(connections.ready) == accepted(remote) == remote.connections() == 1
        await terminal_watch(kernel, first, "unwatch")

        # The place closes the worker IDLE after the watch lets it go, within its own limits to
        # release the watch and stop the worker; meanwhile the listing comes without connecting.
        async with asyncio.timeout(ssh_place.IDLE + RELEASE):
            while place.transport is not None or remote.connections():
                listed = await kernel.call("kernel.terminals.list")
                assert started in listed["terminals"], listed["places"]
                await asyncio.sleep(0.04)
        await asyncio.sleep(ssh_place.IDLE + 0.05)
        listed = await kernel.call("kernel.terminals.list")
        assert any(p["id"] == "ssh-test" and p["reachable"] for p in listed["places"])
        assert started in listed["terminals"]
        assert remote.connections() == 0
        assert len(connections.ready) == accepted(remote) == 1

        await asyncio.gather(
            terminal_watch(kernel, first, "watch"), terminal_watch(kernel, second, "watch")
        )
        assert remote.connections() == 1
        assert len(connections.ready) == accepted(remote) == 2
        await asyncio.gather(
            terminal_watch(kernel, first, "unwatch"), terminal_watch(kernel, second, "unwatch")
        )
        await kernel.call("kernel.terminals.end", TERMINAL)
    assert remote.connections() == 0

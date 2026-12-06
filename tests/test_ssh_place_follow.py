"""A remote log can wait without holding up other requests on its SSH connection."""

import asyncio
import signal
from collections.abc import AsyncGenerator
from contextlib import aclosing
from pathlib import Path

import pytest

from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.kernel.ssh_place import SshPlace
from qoqpit.kernel.ssh_transport import Transport
from tests.ssh_place import computer, connected

pytestmark = pytest.mark.anyio
SshFrames = tuple[list[tuple[int, str]], asyncio.Queue[tuple[int, object]]]


@pytest.fixture
def ssh_frames(monkeypatch: pytest.MonkeyPatch) -> SshFrames:
    send = Transport._send  # noqa: SLF001 - count the actual frames on the fixture SSH connection
    frames: list[tuple[int, str]] = []
    requests: asyncio.Queue[tuple[int, object]] = asyncio.Queue()

    def record(transport: Transport, id: int, operation: str, args: tuple[object, ...]) -> None:
        send(transport, id, operation, args)
        frames.append((id, operation))
        if operation == "follow":
            requests.put_nowait((id, args[1]))

    monkeypatch.setattr(Transport, "_send", record)
    return frames, requests


async def test_idle_follow_shares_the_connection_and_cancels_its_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ssh_frames: SshFrames,
) -> None:
    frames, requests = ssh_frames
    with computer(tmp_path, monkeypatch) as remote:
        log = remote.home / "events.log"
        log.write_bytes(b"before tail\n")
        async with connected(tmp_path / "kernel", remote) as (kernel, place):
            assert isinstance(place, SshPlace)
            follower = place.follow(str(log))
            assert isinstance(follower, AsyncGenerator)
            async with aclosing(follower):
                reading = asyncio.ensure_future(anext(follower))
                try:
                    initial, cursor = await asyncio.wait_for(requests.get(), 3)
                    assert cursor == (None, 0, "")
                    first, cursor = await asyncio.wait_for(requests.get(), 1)
                    assert isinstance(cursor, tuple)
                    assert cursor[0] is not None
                    transport = place.transport
                    assert transport is not None
                    assert initial not in transport.pending
                    async with asyncio.timeout(1):
                        assert await transport.ask("ping") is None
                        await kernel.call(
                            "kernel.terminals.start",
                            {"name": "listener", "place": "ssh-test", "command": ["cat"]},
                        )
                    await asyncio.sleep(0.45)
                    following = [id for id, op in frames if op == "follow"]
                    assert following == [initial, first]
                    assert first in transport.pending
                    assert not reading.done()
                    assert remote.connections() == 1

                    with log.open("ab") as file:
                        file.write(b"after tail\n")
                    assert await asyncio.wait_for(reading, 1) == b"after tail\n"
                finally:
                    reading.cancel()
                    await asyncio.gather(reading, return_exceptions=True)

                reading = asyncio.ensure_future(anext(follower))
                try:
                    second, _ = await asyncio.wait_for(requests.get(), 1)
                    assert second != first
                    assert second in transport.pending
                finally:
                    reading.cancel()
                    await asyncio.gather(reading, return_exceptions=True)
                assert (second, "cancel") in frames
                assert second not in transport.pending
                assert await asyncio.wait_for(transport.ask("ping"), 1) is None
        assert remote.connections() == 0


async def test_tail_resumes_at_the_acknowledged_cursor_after_a_drop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ssh_frames: SshFrames,
) -> None:
    _, requests = ssh_frames
    with computer(tmp_path, monkeypatch) as remote:
        log = remote.home / "events.log"
        log.write_bytes(b"before tail\n")
        async with connected(tmp_path / "kernel", remote) as (_, place):
            assert isinstance(place, SshPlace)
            follower = place.follow(str(log))
            assert isinstance(follower, AsyncGenerator)
            async with aclosing(follower):
                reading = asyncio.ensure_future(anext(follower))
                try:
                    initial, _ = await asyncio.wait_for(requests.get(), 3)
                    waiting, cursor = await asyncio.wait_for(requests.get(), 1)
                    assert isinstance(cursor, tuple)
                    assert cursor[1] == len(b"before tail\n")
                    transport = place.transport
                    assert transport is not None
                    assert initial not in transport.pending
                    reply = transport.pending[waiting]
                    transport.process.send_signal(signal.SIGSTOP)
                    try:
                        with log.open("ab") as file:
                            file.write(b"once across the drop\n")
                    finally:
                        transport.process.kill()
                    with pytest.raises(PlaceUnreachableError):
                        await asyncio.wait_for(asyncio.shield(reply), 1)
                    assert await asyncio.wait_for(reading, 4) == b"once across the drop\n"
                finally:
                    reading.cancel()
                    await asyncio.gather(reading, return_exceptions=True)

                with log.open("ab") as file:
                    file.write(b"next after reconnect\n")
                async with asyncio.timeout(1):
                    assert await anext(follower) == b"next after reconnect\n"
                assert remote.log.read_text().count("Accepted publickey") == 2
        assert remote.connections() == 0

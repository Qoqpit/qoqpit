"""Several users of one terminal on the local place's own tmux socket."""

import asyncio
import base64
import json
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from functools import partial
from pathlib import Path

import pytest

from qoqpit.kernel import tmux_shared
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import (
    JoinedScreen,
    PlaceUnreachableError,
    TerminalNotFoundError,
    TerminalScreen,
)
from qoqpit.kernel.terminal_wire import TERMINAL_NOT_FOUND, TerminalRef
from qoqpit.kernel.terminals import OUTPUT
from qoqpit.kernel.tmux import TmuxAttachment
from qoqpit.kernel.tmux_screen import TmuxScreen
from qoqpit.testing.place_reading import read_until
from tests.places import socket_of
from tests.ssh_place import computer, connected

pytestmark = pytest.mark.anyio
Tmux = Callable[..., Awaitable[str]]


async def tmux(socket: Path, *arguments: str) -> str:
    environment = {
        key: value for key, value in os.environ.items() if key not in {"TMUX", "TMUX_PANE"}
    }
    process = await asyncio.create_subprocess_exec(
        "tmux",
        "-u",
        "-S",
        socket.name,
        *arguments,
        cwd=socket.parent,
        env=environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    return stdout.decode()


async def clients(command: Tmux) -> list[str]:
    listing = await command("list-clients", "-t", "=shared", "-F", "#{client_pid}")
    return listing.splitlines()


@pytest.fixture(params=["local", "ssh"])
async def machine(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[Kernel, str, Tmux]]:
    data = tmp_path / "data"
    if request.param == "local":
        kernel = Kernel(data)
        async with kernel.running():
            yield kernel, "local", partial(tmux, socket_of(data))
        return

    with computer(tmp_path, monkeypatch) as remote:
        async with connected(data, remote) as (kernel, place):

            async def remote_tmux(*arguments: str) -> str:
                return await asyncio.to_thread(remote.tmux, *arguments, time_limit=5)

            yield kernel, place.id, remote_tmux


async def until_output(connection: Connection, text: bytes) -> bytes:
    received = bytearray()
    async with asyncio.timeout(5):
        while text not in received:
            item = await connection.queue.get()
            if isinstance(item, tuple):
                continue
            line = item if isinstance(item, str) else item.take()
            if line is None:
                continue
            message = json.loads(line)
            if message.get("method") == OUTPUT:
                received.extend(base64.b64decode(message["params"]["data"]))
    return bytes(received)


async def test_two_viewers_a_typist_and_a_harness_share_one_tmux_client(
    machine: tuple[Kernel, str, Tmux], monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, place_id, command = machine
    first, second = Connection(), Connection()
    terminal = TerminalRef(place=place_id, name="shared")
    ref = terminal.model_dump()
    started = ref | {"command": ["sh", "-c", "stty -echo; echo ready; exec cat"]}
    await kernel.call("kernel.terminals.start", started)
    try:
        await kernel.terminals.watch(first, terminal)
        await until_output(first, b"ready")
        await kernel.terminals.watch(second, terminal)
        await until_output(second, b"ready")
        viewers = await clients(command)

        for value in (b"first\r", b"second\r"):
            await kernel.call(
                "kernel.terminals.send", ref | {"data": base64.b64encode(value).decode()}
            )
        after_input = await clients(command)
        place = kernel.terminals.place(place_id)
        async with place.attach("shared") as inspection:
            assert isinstance(inspection, JoinedScreen)
            assert b"ready" in await inspection.read_joined()
            with_harness = await clients(command)

        assert b"first\r\nsecond" in await until_output(first, b"second")
        assert b"first\r\nsecond" in await until_output(second, b"second")
        assert len(viewers) == 1
        assert viewers == after_input == with_harness

        begin = TmuxAttachment.begin
        reconnect_attempts = 0

        async def fail_first_reconnect(attachment: TmuxAttachment) -> None:
            nonlocal reconnect_attempts
            reconnect_attempts += 1
            if reconnect_attempts == 1:
                raise PlaceUnreachableError("temporary failure opening the control client")
            await begin(attachment)

        monkeypatch.setattr(TmuxAttachment, "begin", fail_first_reconnect)
        await command("detach-client", "-s", "=shared")
        await until_output(first, b"second")
        await until_output(second, b"second")
        (reconnected,) = await clients(command)
        assert reconnected not in viewers
        assert reconnect_attempts == 2
    finally:
        kernel.terminals.disconnect(first)
        kernel.terminals.disconnect(second)
        await kernel.call("kernel.terminals.end", ref)


async def test_a_real_resize_publishes_the_confirmed_size_once(
    machine: tuple[Kernel, str, Tmux],
) -> None:
    kernel, place_id, command = machine
    observer = Connection()
    topic = "kernel.terminals.resized"
    kernel.events.subscribe(observer, [topic], after=None)
    ref = {"place": place_id, "name": "shared"}
    size = {"width": 93, "height": 27}
    await kernel.call("kernel.terminals.start", ref | {"command": ["cat"]})
    try:
        try:
            await kernel.call("kernel.terminals.resize", ref | size)
            async with asyncio.timeout(5):
                event = await observer.queue.get()
            assert isinstance(event, str)
            message = json.loads(event)
            assert message["method"] == "kernel.event"
            assert message["params"]["topic"] == topic
            assert message["params"]["payload"] == ref | size
            actual = await command(
                "display-message", "-p", "-t", "=shared:", "#{window_width}x#{window_height}"
            )
            assert actual.strip() == "93x27"

            await kernel.call("kernel.terminals.resize", ref | size)
            assert observer.queue.empty()
        finally:
            await kernel.call("kernel.terminals.end", ref)
        with pytest.raises(RpcError) as failed:
            await kernel.call("kernel.terminals.resize", ref | size)
        assert failed.value.code == TERMINAL_NOT_FOUND
        assert observer.queue.empty()
    finally:
        kernel.events.unsubscribe(observer)


@pytest.mark.parametrize("machine", ["local"], indirect=True)
async def test_a_slow_view_recaptures_while_the_other_view_keeps_up(
    machine: tuple[Kernel, str, Tmux], monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, place_id, command = machine
    captured, release = asyncio.Event(), asyncio.Event()
    capture = TmuxAttachment.capture

    async def hold_first_snapshot(attachment: TmuxAttachment) -> tuple[int, TmuxScreen]:
        result = await capture(attachment)
        if not captured.is_set():
            captured.set()
            await release.wait()
        return result

    monkeypatch.setattr(tmux_shared, "BUFFER", 64)
    ref = {"place": place_id, "name": "shared"}
    await kernel.call(
        "kernel.terminals.start",
        ref | {"command": ["sh", "-c", "stty -echo; echo ready; exec cat"]},
    )
    place = kernel.terminals.place(place_id)
    try:
        async with place.attach("shared") as fast:
            await read_until(fast, "ready")
            original_client = await clients(command)
            assert len(original_client) == 1
            async with place.attach("shared") as slow:
                await read_until(slow, "ready")
                for number in range(5):
                    line = f"before the snapshot {number}"
                    await fast.send(f"{line}\r".encode())
                    await read_until(fast, line)
                monkeypatch.setattr(TmuxAttachment, "capture", hold_first_snapshot)
                async with asyncio.timeout(5), asyncio.TaskGroup() as group:
                    pending_screen = group.create_task(slow.read())
                    await captured.wait()
                    for number in range(5):
                        line = f"after the snapshot {number}"
                        await fast.send(f"{line}\r".encode())
                        await read_until(fast, line)
                    release.set()
                fresh = pending_screen.result()
                assert isinstance(fresh, TerminalScreen)
                assert b"before the snapshot 4" in bytes(fresh)
                assert b"after the snapshot 4" in bytes(fresh)
                await fast.send(b"both views continue\r")
                for viewer in (fast, slow):
                    output = await read_until(viewer, "both views continue")
                    assert not isinstance(output, TerminalScreen)
                    assert b"after the snapshot" not in output
                assert await clients(command) == original_client
            assert await clients(command) == original_client
        assert await clients(command) == []
    finally:
        await kernel.call("kernel.terminals.end", ref)


@pytest.mark.parametrize("machine", ["local"], indirect=True)
async def test_an_old_view_stays_ended_when_its_terminal_name_is_reused(
    machine: tuple[Kernel, str, Tmux],
) -> None:
    kernel, place_id, command = machine
    ref = {"place": place_id, "name": "shared"}
    place = kernel.terminals.place(place_id)
    script = 'stty -echo; echo ready; read -r line; printf "%s\\n" "$line"'
    await kernel.call("kernel.terminals.start", ref | {"command": ["sh", "-c", script]})
    async with AsyncExitStack() as old_view:
        previous = await old_view.enter_async_context(place.attach("shared"))
        await read_until(previous, "ready")
        (old_client,) = await clients(command)
        marker = b"last line of the old terminal"
        await previous.send(marker + b"\r")
        tail = bytearray()
        async with asyncio.timeout(5):
            while output := await previous.read():
                tail.extend(output)
        assert marker in tail
        await kernel.call("kernel.terminals.end", ref)

        await kernel.call(
            "kernel.terminals.start",
            ref | {"command": ["sh", "-c", "stty -echo; echo replacement; exec cat"]},
        )
        try:
            async with place.attach("shared") as current:
                assert marker not in await read_until(current, "replacement")
                (new_client,) = await clients(command)
                assert old_client != new_client
                assert await previous.read() == b""
                with pytest.raises(TerminalNotFoundError):
                    await previous.send(b"input to the old terminal\r")
                await old_view.aclose()
                assert await clients(command) == [new_client]
                await current.send(b"input to the new terminal\r")
                output = await read_until(current, "input to the new terminal")
                assert b"input to the old terminal" not in output
        finally:
            await kernel.call("kernel.terminals.end", ref)

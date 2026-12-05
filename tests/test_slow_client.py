"""A client that never reads, against the kernel's own server run in this process, where
what the kernel keeps for that client can be seen directly instead of through the memory
of the whole process."""

import asyncio
import base64
import gc
import json
import os
import socket
import struct
import weakref
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest import mock

import anyio
import pytest
from anyio import to_thread
from websockets.asyncio.client import ClientConnection, connect

from qoqpit.kernel.api import web
from qoqpit.kernel.api.events import QUEUE, Connection, Outgoing
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.server import HOST, kernel_server
from tests.kernel import free_listener

pytestmark = pytest.mark.anyio

SUBSCRIBE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "kernel.subscribe",
    "params": {"topics": ["kernel.ping"]},
}
BIG = "x" * 65536
PUBLISHED = QUEUE + 300
"""Events published to the silent client, 36 MiB; it is closed long before the last."""
TOO_SLOW = f"too slow: {QUEUE} messages were waiting".encode()
CLOSE_FRAME = b"\x88" + bytes([len(TOO_SLOW) + 2]) + struct.pack(">H", 1008) + TOO_SLOW


FINAL_TEXT, MASKED, LENGTH_16, LENGTH_64 = 0x81, 0x80, 126, 127
"""A WebSocket frame's first byte for one whole text message, the mask bit of its second
byte, and the second byte's values that announce a 16- or 64-bit length."""


def masked_length(length: int) -> bytes:
    """A client frame's payload length in the shortest form, with the mask bit."""
    if length < LENGTH_16:
        return bytes([MASKED | length])
    if length < 1 << 16:
        return bytes([MASKED | LENGTH_16]) + struct.pack(">H", length)
    return bytes([MASKED | LENGTH_64]) + struct.pack(">Q", length)


class SilentWebSocket:
    """A WebSocket client with a small receive buffer that reads the answer to its
    subscription and nothing after it."""

    def __init__(self, port: int) -> None:
        self.socket = socket.socket()
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        self.socket.settimeout(10)
        self.socket.connect((HOST, port))
        key = base64.b64encode(os.urandom(16)).decode()
        self.socket.sendall(
            f"GET /api/v1/ws HTTP/1.1\r\nHost: {HOST}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += self.exactly(1)
        assert head.startswith(b"HTTP/1.1 101 ")

    def exactly(self, count: int) -> bytes:
        """The next `count` bytes; the connection ending before them is an error."""
        received = b""
        while len(received) < count:
            chunk = self.socket.recv(count - len(received))
            if not chunk:
                raise ConnectionError(
                    f"the connection ended after {len(received)} of {count} bytes"
                )
            received += chunk
        return received

    def subscribe(self) -> Any:
        """Subscribe and read the answer, the last thing this client reads."""
        payload, mask = json.dumps(SUBSCRIBE).encode(), os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.socket.sendall(bytes([FINAL_TEXT]) + masked_length(len(payload)) + mask + masked)
        opcode, length = self.exactly(2)
        assert opcode == FINAL_TEXT
        if length == LENGTH_16:
            (length,) = struct.unpack(">H", self.exactly(2))
        elif length == LENGTH_64:
            (length,) = struct.unpack(">Q", self.exactly(8))
        return json.loads(self.exactly(length))

    def read_until(self, end: bytes) -> bytes:
        """Everything received up to `end`, or up to the connection's end."""
        received = b""
        while not received.endswith(end) and (chunk := self.socket.recv(1 << 20)):
            received += chunk
        return received


@asynccontextmanager
async def serving(kernel: Kernel) -> AsyncIterator[int]:
    """The kernel's server on a free loopback port, for as long as the block runs."""
    with free_listener() as (listening, port):
        server = kernel_server(kernel, port)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(server.serve, [listening])
            try:
                yield port
            finally:
                server.should_exit = True


async def test_serving_passes_the_original_open_listener_to_the_server() -> None:
    with (
        mock.patch.object(socket, "create_server") as create_server,
        mock.patch("tests.test_slow_client.kernel_server") as make_server,
    ):
        listener = create_server.return_value
        listener.__enter__.return_value = listener
        listener.getsockname.return_value = (HOST, 4046)

        def check_listener(sockets: list[socket.socket]) -> None:
            assert sockets == [listener]
            listener.close.assert_not_called()
            listener.__exit__.assert_not_called()

        serve = mock.AsyncMock(side_effect=check_listener)
        make_server.return_value.serve = serve
        async with serving(Kernel()) as port:
            pass

    create_server.assert_called_once_with((HOST, 0))
    serve.assert_awaited_once()
    assert port == 4046


class CountedQueue(asyncio.Queue[Outgoing]):
    """A connection's queue that counts the characters of the serialized messages waiting
    in it, and the most that ever waited, both in messages and in characters."""

    def __init__(self, maxsize: int) -> None:
        super().__init__(maxsize)
        self.characters = 0
        self.most = (0, 0)

    def put_nowait(self, item: Outgoing) -> None:
        super().put_nowait(item)
        self.characters += characters(item)
        self.most = max(self.most[0], self.qsize()), max(self.most[1], self.characters)

    def get_nowait(self) -> Outgoing:
        item = super().get_nowait()
        self.characters -= characters(item)
        return item


def characters(message: Outgoing) -> int:
    """The characters waiting in one message; a pending source keeps its own elsewhere."""
    if isinstance(message, str):
        return len(message)
    return sum(map(len, message)) if isinstance(message, tuple) else 0


class CountedConnection(Connection):
    def __init__(self) -> None:
        super().__init__()
        self.counted = CountedQueue(self.queue.maxsize)
        self.queue = self.counted


async def publish(kernel: Kernel, reading: ClientConnection) -> None:
    """Publish one big event and see the reading client receive it."""
    await kernel.call("kernel.ping", {"message": BIG})
    with anyio.fail_after(5):
        event = json.loads(await reading.recv())
    assert event["params"]["payload"]["message"] == BIG


async def test_a_websocket_client_that_never_reads_is_closed_and_little_is_kept_for_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(web, "Connection", CountedConnection)
    kernel = Kernel()
    async with serving(kernel) as port:
        silent = await to_thread.run_sync(SilentWebSocket, port)
        try:
            assert (await to_thread.run_sync(silent.subscribe))["result"]["reload"] is False
            (stuck,) = kernel.events.connections
            assert isinstance(stuck, CountedConnection)
            async with connect(f"ws://{HOST}:{port}/api/v1/ws") as reading:
                await reading.send(json.dumps(SUBSCRIBE))
                with anyio.fail_after(5):
                    json.loads(await reading.recv())
                for _ in range(PUBLISHED):
                    await publish(kernel, reading)
                # What waited for the silent client at most: the queue's limit in messages,
                # and so, for this stream of equal ASCII events, at most that many times one
                # serialized event in characters, which are bytes here.
                most_messages, most_characters = stuck.counted.most
                assert most_messages == QUEUE
                assert most_characters <= QUEUE * len(kernel.events.history[-1].notification)
                received = await to_thread.run_sync(silent.read_until, CLOSE_FRAME)
                assert (stuck.queue.qsize(), stuck.counted.characters) == (0, 0)
                released = anyio.Event()
                weakref.finalize(stuck, released.set)
                del stuck
                for _ in range(QUEUE):
                    await publish(kernel, reading)
                gc.collect()
                with anyio.fail_after(5):
                    await released.wait()
                assert len(kernel.events.connections) == 1
        finally:
            silent.socket.close()

    assert received.endswith(CLOSE_FRAME)
    assert len(received) < PUBLISHED * len(BIG) / 2

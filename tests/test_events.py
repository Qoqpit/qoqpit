import asyncio
import json
from typing import Any

import pytest

from qoqpit.kernel.api.events import HISTORY, HISTORY_SIZE, QUEUE, Connection, Outgoing
from qoqpit.kernel.core import Kernel

pytestmark = pytest.mark.anyio


def messages(outgoing: Outgoing) -> list[Any]:
    assert isinstance(outgoing, str | tuple)
    return [json.loads(text) for text in ((outgoing,) if isinstance(outgoing, str) else outgoing)]


async def test_a_subscriber_that_never_reads_is_cut_off_and_others_keep_receiving() -> None:
    kernel = Kernel()
    stuck, reading = Connection(), Connection()
    for connection in (stuck, reading):
        kernel.events.subscribe(connection, ["kernel.ping"], None)
    received: list[Any] = []

    async def read() -> None:
        while True:
            received.extend(messages(await reading.queue.get()))

    reader = asyncio.create_task(read())
    published = 4 * HISTORY
    for number in range(published):
        await kernel.call("kernel.ping", {"message": str(number)})
        assert stuck.queue.qsize() <= QUEUE
        assert len(kernel.events.history) <= HISTORY
        await asyncio.sleep(0)
    reader.cancel()

    assert stuck.closed.is_set()
    assert stuck.reason == f"too slow: {QUEUE} messages were waiting"
    assert stuck.queue.empty()
    assert kernel.events.connections == {reading}
    assert [message["params"]["sequence"] for message in received] == list(range(1, published + 1))


async def test_the_history_is_bounded_in_count_and_size() -> None:
    kernel = Kernel()
    for number in range(2 * HISTORY):
        await kernel.call("kernel.ping", {"message": str(number)})
    assert len(kernel.events.history) == HISTORY
    assert kernel.events.history[-1].sequence == 2 * HISTORY

    big = "x" * (HISTORY_SIZE // 10)
    for _ in range(20):
        await kernel.call("kernel.ping", {"message": big})
    assert sum(len(event.notification) for event in kernel.events.history) <= HISTORY_SIZE
    assert len(kernel.events.history) == 9


async def test_a_replay_longer_than_the_queue_arrives_whole_and_in_order() -> None:
    kernel = Kernel()
    for number in range(QUEUE + 44):
        await kernel.call("kernel.ping", {"message": str(number)})
    connection = Connection()

    assert kernel.events.subscribe(connection, ["kernel.ping"], 0) is False
    assert not connection.closed.is_set()
    replayed = messages(connection.queue.get_nowait())
    assert [message["params"]["sequence"] for message in replayed] == list(range(1, QUEUE + 45))

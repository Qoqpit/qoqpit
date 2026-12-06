"""Reusing a terminal name while an old watch still has messages queued."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES, Attachment
from qoqpit.kernel.terminal_wire import TERMINAL_NOT_FOUND
from qoqpit.testing.places import FakePlace
from tests.test_terminals import REF, outputs, settle, take_all

pytestmark = pytest.mark.anyio


async def test_a_queued_watch_end_cannot_follow_a_replacement_terminal_start() -> None:
    kernel, place = Kernel(), FakePlace()
    kernel.contributions.add(PLACES, "test", place)
    ref = REF.model_dump()
    start = {**ref, "command": ["cat"]}
    await kernel.call("kernel.terminals.start", start)
    clients = [Connection(), Connection()]
    for client in clients:
        kernel.events.subscribe(client, ["kernel.terminals.changed"], None)
        await kernel.terminals.watch(client, REF)
    await settle()
    place.terminals_by_name[REF.name].output(b"last output of the old terminal")
    await kernel.call("kernel.terminals.end", ref)
    await settle()
    await kernel.call("kernel.terminals.start", start)

    for client in clients:
        frames = take_all(client)
        changes = [
            frame["params"]["payload"]["change"] for frame in frames if "topic" in frame["params"]
        ]
        assert changes == ["ended", "started"]
        restarted = next(
            i
            for i, frame in enumerate(frames)
            if frame["params"].get("payload", {}).get("change") == "started"
        )
        assert outputs(frames[restarted + 1 :]) == []
        await kernel.terminals.watch(client, REF)
    await settle()
    for client in clients:
        [screen] = outputs(take_all(client))
        assert screen["screen"]
        assert not screen["ended"]
        kernel.terminals.disconnect(client)


class PlaceWithSlowEnd(FakePlace):
    def __init__(self) -> None:
        super().__init__()
        self.removed = asyncio.Event()
        self.finish = asyncio.Event()

    async def end(self, name: str) -> None:
        await super().end(name)
        self.removed.set()
        await self.finish.wait()


async def test_a_start_is_published_after_an_end_already_in_progress() -> None:
    kernel, place = Kernel(), PlaceWithSlowEnd()
    kernel.contributions.add(PLACES, "test", place)
    ref = REF.model_dump()
    start = {**ref, "command": ["cat"]}
    await kernel.call("kernel.terminals.start", start)
    events = Connection()
    kernel.events.subscribe(events, ["kernel.terminals.changed"], None)

    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        tasks.create_task(kernel.call("kernel.terminals.end", ref))
        await place.removed.wait()
        tasks.create_task(kernel.call("kernel.terminals.start", start))
        await settle()
        place.finish.set()

    changes = [frame["params"]["payload"]["change"] for frame in take_all(events)]
    assert changes == ["ended", "started"]


class PlaceWithSlowAttach(FakePlace):
    def __init__(self) -> None:
        super().__init__()
        self.attaching = asyncio.Event()
        self.finish = asyncio.Event()

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        attach = super().attach

        @asynccontextmanager
        async def attached() -> AsyncIterator[Attachment]:
            self.attaching.set()
            await self.finish.wait()
            async with attach(name) as attachment:
                yield attachment

        return attached()


async def test_input_waiting_for_an_old_attachment_settles_when_the_name_is_reused() -> None:
    kernel, place = Kernel(), PlaceWithSlowAttach()
    kernel.contributions.add(PLACES, "test", place)
    ref = REF.model_dump()
    start = {**ref, "command": ["cat"]}
    await kernel.call("kernel.terminals.start", start)

    old_send = asyncio.create_task(kernel.call("kernel.terminals.send", {**ref, "data": "b2xk"}))
    try:
        async with asyncio.timeout(5):
            await place.attaching.wait()
        await place.end(REF.name)
        await kernel.call("kernel.terminals.start", start)
        await settle()
        assert old_send.done()
        with pytest.raises(RpcError) as error:
            await old_send
        assert error.value.code == TERMINAL_NOT_FOUND

        place.finish.set()
        await kernel.call("kernel.terminals.send", {**ref, "data": "bmV3"})
        assert place.terminals_by_name[REF.name].screen == b"new"
    finally:
        old_send.cancel()
        await asyncio.gather(old_send, return_exceptions=True)
        await kernel.call("kernel.terminals.end", ref)

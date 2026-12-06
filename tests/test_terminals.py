"""Terminals through the API, in-process: budgets, resynchronisation and order."""

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import pytest

from qoqpit.kernel import terminals as terminals_module
from qoqpit.kernel.api.events import Connection, Outgoing
from qoqpit.kernel.api.table import INPUT_UNCERTAIN, INVALID_PARAMS, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import (
    PLACES,
    Attachment,
    PlaceState,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalRepaint,
)
from qoqpit.kernel.terminal_wire import TERMINAL_EXISTS, TERMINAL_NOT_FOUND, TerminalRef
from qoqpit.kernel.terminals import CHUNK, OUTPUT, OUTPUT_LIMIT, SCREEN_LIMIT
from qoqpit.testing.places import CLEAR, FakePlace, FakeTerminal

pytestmark = pytest.mark.anyio

REF = TerminalRef(place="fake", name="one")
KEY = ("fake", "one")


def texts(outgoing: Outgoing) -> list[Any]:
    if isinstance(outgoing, str):
        return [json.loads(outgoing)]
    if isinstance(outgoing, tuple):
        return [json.loads(text) for text in outgoing]
    taken = outgoing.take()
    return [] if taken is None else [json.loads(taken)]


def outputs(messages: list[Any]) -> list[Any]:
    return [message["params"] for message in messages if message.get("method") == OUTPUT]


def data(params: Any) -> bytes:
    return base64.b64decode(params["data"])


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - the condition is another task's progress
            await asyncio.sleep(0)


def take_all(connection: Connection) -> list[Any]:
    """What a client that reads everything now receives, until nothing is waiting."""
    received = []
    while not connection.queue.empty():
        received += texts(connection.queue.get_nowait())
    return received


class Reader:
    """A client that reads all the time."""

    def __init__(self, connection: Connection) -> None:
        self.connection = connection
        self.screens: list[bytes] = []
        self.output = bytearray()
        self.task = asyncio.create_task(self._read())

    async def caught_up(self, size: int) -> None:
        await until(lambda: len(self.output) == size)

    async def _read(self) -> None:
        while True:
            for params in outputs(texts(await self.connection.queue.get())):
                if params["screen"]:
                    self.screens.append(data(params))
                else:
                    self.output += data(params)


@pytest.fixture
async def kernel() -> tuple[Kernel, FakePlace]:
    kernel, fake = Kernel(), FakePlace()
    kernel.contributions.add(PLACES, "test", fake)
    await kernel.call(
        "kernel.terminals.start", {"place": "fake", "name": "one", "command": ["cat"]}
    )
    return kernel, fake


def terminal(fake: FakePlace) -> FakeTerminal:
    return fake.terminals_by_name["one"]


async def test_a_watcher_that_is_never_read_keeps_within_its_budget_and_others_keep_up(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, fake = kernel
    stuck, reading = Connection(), Connection()
    await kernel_.terminals.watch(stuck, REF)
    await kernel_.terminals.watch(reading, REF)
    reader = Reader(reading)
    await settle()
    sent = bytearray()
    most = 0
    for number in range(12 * (1 << 20) // CHUNK):
        chunk = bytes([65 + number % 26]) * CHUNK
        terminal(fake).output(chunk)
        sent += chunk
        await reader.caught_up(len(sent))
        most = max(most, kernel_.terminals.holdings()[stuck][KEY])
        assert stuck.queue.qsize() <= 1
    reader.task.cancel()

    assert most <= SCREEN_LIMIT + OUTPUT_LIMIT
    assert kernel_.terminals.holdings()[stuck][KEY] == 0
    assert not stuck.closed.is_set()
    assert reader.screens == [CLEAR]
    assert reader.output == sent


async def test_after_falling_behind_a_watcher_gets_the_current_screen_then_new_output(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, fake = kernel
    behind = Connection()
    await kernel_.terminals.watch(behind, REF)
    await settle()
    for _ in range(OUTPUT_LIMIT // CHUNK + 1):
        terminal(fake).output(b"x" * CHUNK)
        await settle()
    assert kernel_.terminals.holdings()[behind][KEY] == 0

    first = take_all(behind)
    await settle()
    screen = outputs(take_all(behind))
    terminal(fake).output(b"after")
    await settle()
    after = outputs(take_all(behind))

    assert first == []
    assert [params["screen"] for params in screen] == [True]
    assert data(screen[0]) == CLEAR + bytes(terminal(fake).screen[: -len(b"after")])
    assert [(data(params), params["screen"]) for params in after] == [(b"after", False)]


@pytest.mark.parametrize(("size", "sent"), [(SCREEN_LIMIT, True), (SCREEN_LIMIT + 1, False)])
async def test_a_screen_within_its_budget_is_sent_whole_and_a_larger_one_not_at_all(
    kernel: tuple[Kernel, FakePlace], size: int, *, sent: bool
) -> None:
    kernel_, fake = kernel
    terminal(fake).screen[:] = b"s" * (size - len(CLEAR))
    watching = Connection()
    await kernel_.terminals.watch(watching, REF)
    await settle()
    assert kernel_.terminals.holdings()[watching][KEY] == (size if sent else 0)
    terminal(fake).output(b"next")
    await settle()

    first, following = outputs(take_all(watching))

    assert first["screen"] is sent
    assert first["screenTooLarge"] is not sent
    assert len(data(first)) == (size if sent else 0)
    assert data(following) == b"next"


async def test_watching_again_resends_the_screen_and_holds_one_attachment(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, fake = kernel
    connection = Connection()
    for _ in range(3):
        await kernel_.terminals.watch(connection, REF)
        await settle()
    assert len(terminal(fake).watchers) == 1
    assert [params["screen"] for params in outputs(take_all(connection))] == [True]

    kernel_.terminals.unwatch(connection, KEY)
    await settle()
    assert terminal(fake).watchers == set()
    assert kernel_.terminals.watchers == {}

    await kernel_.terminals.watch(connection, REF)
    await settle()
    kernel_.terminals.disconnect(connection)
    await settle()
    assert terminal(fake).watchers == set()
    assert kernel_.terminals.watchers == {}


@pytest.mark.parametrize(("size", "sent"), [(SCREEN_LIMIT, True), (SCREEN_LIMIT + 1, False)])
async def test_a_final_repaint_uses_the_screen_budget_without_resetting_the_view(
    kernel: tuple[Kernel, FakePlace], size: int, *, sent: bool
) -> None:
    kernel_, fake = kernel
    watching = Connection()
    await kernel_.terminals.watch(watching, REF)
    await settle()
    assert [params["screen"] for params in outputs(take_all(watching))] == [True]

    terminal(fake).output(b"last streamed output")
    repaint = TerminalRepaint(b"s" * size)
    terminal(fake).output(repaint)
    await settle()
    assert kernel_.terminals.holdings()[watching][KEY] == len(b"last streamed output") + (
        size if sent else 0
    )
    await kernel_.call("kernel.terminals.end", {"place": "fake", "name": "one"})
    await settle()

    frames = outputs(take_all(watching))
    assert frames[-1]["ended"]
    assert all(not frame["screen"] and len(data(frame)) <= CHUNK for frame in frames)
    assert b"".join(data(frame) for frame in frames) == b"last streamed output" + (
        repaint if sent else b""
    )


async def test_an_ended_terminal_ends_its_watches_and_is_published_once(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, fake = kernel
    events = Connection()
    kernel_.events.subscribe(events, ["kernel.terminals.changed"], None)
    first, second = Connection(), Connection()
    await kernel_.terminals.watch(first, REF)
    await kernel_.terminals.watch(second, REF)
    await settle()

    await kernel_.call("kernel.terminals.end", {"place": "fake", "name": "one"})
    await settle()

    for connection in (first, second):
        assert [params["ended"] for params in outputs(take_all(connection))] == [False, True]
    changes = [message["params"]["payload"] for message in take_all(events)]
    assert changes == [{"place": "fake", "name": "one", "change": "ended"}]
    assert kernel_.terminals.watchers == {}
    assert fake.terminals_by_name == {}


async def test_input_from_several_clients_is_applied_in_arrival_order(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, fake = kernel
    letters = [chr(code) for code in range(ord("a"), ord("z") + 1)]
    await asyncio.gather(
        *(
            kernel_.call(
                "kernel.terminals.send",
                {
                    "place": "fake",
                    "name": "one",
                    "data": base64.b64encode(letter.encode()).decode(),
                },
            )
            for letter in letters
        )
    )

    assert bytes(terminal(fake).screen) == "".join(letters).encode()


async def test_a_terminal_has_the_size_of_the_most_recent_resize(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, fake = kernel
    for width, height in [(100, 30), (60, 20), (132, 43)]:
        await kernel_.call(
            "kernel.terminals.resize",
            {"place": "fake", "name": "one", "width": width, "height": height},
        )

    assert (terminal(fake).info.width, terminal(fake).info.height) == (132, 43)
    listed = await kernel_.call("kernel.terminals.list")
    assert (listed["terminals"][0]["width"], listed["terminals"][0]["height"]) == (132, 43)


class SilentPlace(FakePlace):
    async def terminals(self) -> list[TerminalInfo]:
        await asyncio.sleep(60)
        return []


class BrokenPlace(FakePlace):
    async def terminals(self) -> list[TerminalInfo]:
        raise RuntimeError("wires crossed")


async def test_places_that_cannot_be_reached_are_named_and_the_others_listed(
    kernel: tuple[Kernel, FakePlace], monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel_, _ = kernel
    monkeypatch.setattr(terminals_module, "PLACE_WAIT", 0.1)
    down = FakePlace("down", "Switched off")
    down.reachable = PlaceState(reachable=False, reason="the machine is stopped")
    for place in (down, SilentPlace("silent", "Silent"), BrokenPlace("broken", "Broken")):
        kernel_.contributions.add(PLACES, "test", place)

    listed = await kernel_.call("kernel.terminals.list")

    assert [(t["place"], t["name"], t["alive"]) for t in listed["terminals"]] == [
        ("fake", "one", True)
    ]
    assert {p["id"]: (p["reachable"], p["reason"]) for p in listed["places"]} == {
        "broken": (False, "failed: wires crossed"),
        "down": (False, "the machine is stopped"),
        "fake": (True, None),
        "silent": (False, "no answer within 0.1 s"),
    }


@pytest.mark.parametrize(
    ("method", "params", "code"),
    [
        ("start", {"name": "one", "command": ["cat"]}, TERMINAL_EXISTS),
        ("end", {"name": "none"}, TERMINAL_NOT_FOUND),
        ("send", {"name": "none", "data": "eA=="}, TERMINAL_NOT_FOUND),
        ("send", {"name": "one", "data": "not base64!"}, INVALID_PARAMS),
        ("end", {"place": "nowhere", "name": "one"}, INVALID_PARAMS),
        ("start", {"name": "bad name", "command": ["cat"]}, INVALID_PARAMS),
        ("start", {"name": "two", "command": []}, INVALID_PARAMS),
    ],
)
async def test_errors_name_the_place_and_the_terminal(
    kernel: tuple[Kernel, FakePlace], method: str, params: dict[str, Any], code: int
) -> None:
    kernel_, _ = kernel
    with pytest.raises(RpcError) as raised:
        await kernel_.call(f"kernel.terminals.{method}", {"place": "fake"} | params)

    assert raised.value.code == code
    if code != INVALID_PARAMS:
        assert raised.value.data == {"place": "fake", "name": params["name"]}


async def test_watching_a_terminal_that_is_not_there_is_an_error(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, _ = kernel
    with pytest.raises(RpcError) as raised:
        await kernel_.terminals.watch(Connection(), TerminalRef(place="fake", name="none"))

    assert raised.value.code == TERMINAL_NOT_FOUND
    assert kernel_.terminals.watchers == {}


async def test_a_watch_ends_without_ending_the_terminal_when_its_place_is_lost(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, fake = kernel
    events, watching = Connection(), Connection()
    kernel_.events.subscribe(events, ["kernel.terminals.changed"], None)
    await kernel_.terminals.watch(watching, REF)
    await settle()
    kernel_.contributions.remove(PLACES, "fake")
    kernel_.terminals.watchers[watching][KEY].start()
    await settle()

    assert [params["ended"] for params in outputs(take_all(watching))] == [True]
    assert take_all(events) == []
    assert "one" in fake.terminals_by_name


async def test_an_unwatched_watcher_leaves_nothing_behind_for_a_later_watch(
    kernel: tuple[Kernel, FakePlace],
) -> None:
    kernel_, fake = kernel
    connection = Connection()
    await kernel_.terminals.watch(connection, REF)
    await settle()
    for _ in range(OUTPUT_LIMIT // CHUNK + 1):
        terminal(fake).output(b"x" * CHUNK)
        await settle()
    assert kernel_.terminals.holdings()[connection][KEY] == 0
    assert connection.queue.qsize() == 1

    kernel_.terminals.unwatch(connection, KEY)
    await settle()
    assert terminal(fake).watchers == set()
    await kernel_.terminals.watch(connection, REF)
    await settle()
    received = take_all(connection)
    await settle()
    received += take_all(connection)

    assert [params["screen"] for params in outputs(received)] == [True]
    assert len(terminal(fake).watchers) == 1


class Flaky:
    """An attachment whose sending fails after the input was recorded as typed."""

    def __init__(self, place: "FlakyPlace", attachment: Attachment) -> None:
        self.place, self.attachment = place, attachment

    async def read(self) -> bytes:
        return await self.attachment.read()

    async def send(self, data: bytes) -> None:
        if self.place.detached:
            self.place.detached = False
            raise TerminalNotFoundError("the attachment detached before receiving input")
        self.place.typed.append(data)
        if self.place.failures:
            self.place.failures -= 1
            raise ConnectionResetError("connection lost")
        await self.attachment.send(data)

    async def resize(self, width: int, height: int) -> None:
        if self.place.failures:
            self.place.failures -= 1
            raise ConnectionResetError("connection lost")
        await self.attachment.resize(width, height)


class FlakyPlace(FakePlace):
    def __init__(self) -> None:
        super().__init__()
        self.typed: list[bytes] = []
        self.failures = 0
        self.detached = False
        self.attachments = 0

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        @asynccontextmanager
        async def attached() -> AsyncIterator[Attachment]:
            async with super(FlakyPlace, self).attach(name) as attachment:
                self.attachments += 1
                yield Flaky(self, attachment)

        return attached()


@pytest.fixture
async def flaky() -> tuple[Kernel, FlakyPlace]:
    kernel, place = Kernel(), FlakyPlace()
    kernel.contributions.add(PLACES, "test", place)
    await kernel.call(
        "kernel.terminals.start", {"place": "fake", "name": "one", "command": ["cat"]}
    )
    return kernel, place


async def test_input_that_failed_on_the_way_is_reported_uncertain_and_never_sent_twice(
    flaky: tuple[Kernel, FlakyPlace],
) -> None:
    kernel, place = flaky
    place.failures = 1
    with pytest.raises(RpcError) as raised:
        await kernel.call("kernel.terminals.send", {"place": "fake", "name": "one", "data": "bHM="})
    assert raised.value.code == INPUT_UNCERTAIN == -32005
    assert place.typed == [b"ls"]

    await kernel.call("kernel.terminals.send", {"place": "fake", "name": "one", "data": "cHdk"})

    assert place.typed == [b"ls", b"pwd"]
    assert bytes(place.terminals_by_name["one"].screen) == b"pwd"


async def test_input_can_use_a_new_attachment_if_the_old_one_detached_before_writing(
    flaky: tuple[Kernel, FlakyPlace],
) -> None:
    kernel, place = flaky
    target = {"place": "fake", "name": "one"}
    await kernel.call("kernel.terminals.send", target | {"data": "bHM="})
    place.detached = True
    await kernel.call("kernel.terminals.send", target | {"data": "cHdk"})

    assert place.typed == [b"ls", b"pwd"]
    assert place.attachments == 2


async def test_a_resize_that_failed_is_made_again_on_a_new_attachment(
    flaky: tuple[Kernel, FlakyPlace],
) -> None:
    kernel, place = flaky
    place.failures = 1
    await kernel.call(
        "kernel.terminals.resize", {"place": "fake", "name": "one", "width": 90, "height": 30}
    )

    info = place.terminals_by_name["one"].info
    assert (info.width, info.height) == (90, 30)

import anyio
import pytest

from qoqpit.kernel.harnesses import Harness, LaunchRequest, Running, TerminalInputSession
from qoqpit.kernel.places import TerminalInfo
from qoqpit.testing.harness_events import until
from tests.copilot_stand_in import event
from tests.test_copilot import (
    CopilotPlace,
    fixture_harness,  # noqa: F401 - pytest registers the imported fixture
)

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli")]


async def test_settled_watcher_leaves_the_screen_until_input_needs_it(
    copilot_harness: Harness,
) -> None:
    place = CopilotPlace()
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    driver = place.drivers["one"]
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        driver.write("assistant.turn_start", {})
        await until(session, "working")
        driver.finish()
        await until(session, "idle")
        with anyio.fail_after(2):
            target = place.polls + 3
            while place.polls < target:  # noqa: ASYNC110 - watch the fake terminal polls
                await anyio.sleep(0.01)
            captures = place.captures
            assert captures > 0
            target = place.polls + 5
            while place.polls < target:  # noqa: ASYNC110 - watch the fake terminal polls
                await anyio.sleep(0.01)
        assert place.captures == captures

        driver.screen(draft="someone else's draft")
        assert await session.send("let me in") == "queued"
        assert place.captures > captures
        assert place.typed["one"] == []

        driver.screen()
        driver.write("permission.requested", {"requestId": "consent"})
        await until(session, "waiting", "permission")
        assert await session.send("let me in") == "queued"
        assert place.typed["one"] == []

        driver.write("permission.completed", {"requestId": "consent"})
        await until(session, "idle")
        assert await session.send("let me in") == "delivered"
        assert await driver.received() == ["let me in"]


async def test_event_log_follows_complete_lines_across_replacement_and_end(
    copilot_harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place = CopilotPlace()
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    path = place.logs["one"]
    first = event("user.message", {"content": "first"}, "first")
    second = event("user.message", {"content": "second"}, "second")
    third = event("user.message", {"content": "after replacement"}, "third")
    last = event("user.message", {"content": "at end"}, "last")
    terminals = place.terminals

    async def close_log() -> list[TerminalInfo]:
        live = await terminals()
        if not live:
            place.append_file(path, last)
        return live

    monkeypatch.setattr(place, "terminals", close_log)
    place.write_file(path, first + second[:-1])
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        events = session.events()
        with anyio.fail_after(2):
            assert (await anext(events)).id == "first"
        with anyio.move_on_after(0.15) as timeout:
            await anext(session.events(after="first"))
        assert timeout.cancelled_caught

        place.append_file(path, b"\n")
        with anyio.fail_after(2):
            assert (await anext(events)).id == "second"
        place.replace_file(path, second + third)
        with anyio.fail_after(2):
            replacement = await anext(events)
        assert replacement.id == "third"
        assert replacement.position is not None
        assert replacement.position.offset == len(second)

        await session.end()
        assert [item.id async for item in events] == ["last"]
        assert [item.id async for item in session.events()] == ["first", "second", "third", "last"]


async def test_history_includes_snapshot_records_ahead_of_the_live_tail(
    copilot_harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place = CopilotPlace()
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    driver = place.drivers["one"]
    path = place.logs["one"]
    reading, finish_read = anyio.Event(), anyio.Event()
    read_file = place.read_file

    async def hold_snapshot(file: str) -> bytes:
        if file == path:
            reading.set()
            await finish_read.wait()
        return await read_file(file)

    monkeypatch.setattr(place, "read_file", hold_snapshot)
    driver.write("user.message", {"content": "first"}, "first")

    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        assert isinstance(session, TerminalInputSession)
        events = session.events()

        async def check_snapshot() -> None:
            snapshot = await session.input_history()
            assert snapshot is not None
            assert [item.id for item in snapshot] == ["first", "second", "third"]

        with anyio.fail_after(2):
            assert (await anext(events)).id == "first"
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(check_snapshot)
                await reading.wait()
                driver.write("user.message", {"content": "second"}, "second")
                assert (await anext(events)).id == "second"
                driver.write("user.message", {"content": "third"}, "third")
                finish_read.set()

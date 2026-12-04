"""Sessions when an agent will not end, a harness will not open, or calls overlap."""

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.harnesses import Launch, LaunchRequest, Running
from qoqpit.kernel.places import Place, PlaceUnreachableError, TerminalInfo
from qoqpit.kernel.session_records import SESSIONS_FILE
from qoqpit.testing.fake_harness import Ends, FakeHarness, FakeSession, Takes
from qoqpit.testing.places import FakePlace
from tests.sessions import CHANGED, IN_A_TERMINAL, create, listed, received, refusal, running

pytestmark = pytest.mark.anyio


class FlakyPlace(FakePlace):
    """A fake place that, while `down`, cannot end terminals, while `stuck` cannot
    remove files, and while `unreadable` cannot list its terminals."""

    down = False
    stuck = False
    unreadable = False

    async def terminals(self) -> list[TerminalInfo]:
        if self.unreadable:
            raise PlaceUnreachableError("the machine does not answer")
        return await super().terminals()

    async def end(self, name: str) -> None:
        if self.down:
            raise PlaceUnreachableError("the machine is stopped")
        await super().end(name)

    async def discard(self, launch: str) -> None:
        if self.stuck:
            raise PlaceUnreachableError("the machine is stopped")
        await super().discard(launch)


class FlakyHarness(FakeHarness):
    """A fake harness that cannot open the sessions in `broken`."""

    def __init__(self, **options: Any) -> None:
        super().__init__(**options)
        self.broken: set[str] = set()

    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[FakeSession]:
        if running.session in self.broken:
            raise RuntimeError("the transcript is unreadable")
        async with super().open(running, place) as session:
            yield session


async def test_an_agent_whose_terminal_does_not_end_keeps_its_record_until_a_retry() -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FlakyPlace()
    async with running(None, harness, place) as kernel:
        session = await create(kernel)
        id = {"id": session["id"]}
        place.down = True

        error = await refusal(kernel, "kernel.sessions.end", id)
        after_failure = await kernel.call("kernel.sessions.get", id)
        not_removed = await refusal(kernel, "kernel.sessions.remove", id)
        place.down = False
        ended = await kernel.call("kernel.sessions.end", id)

    assert error.code == REFUSED
    assert error.data["reason"] == "the agent did not end: the machine is stopped"
    assert after_failure["state"] == "idle"
    assert not_removed.data["reason"] == "only an ended session is removed"
    assert ended["state"] == "ended"
    assert await place.terminals() == []


async def test_files_left_in_the_place_do_not_undo_a_confirmed_end() -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FlakyPlace()
    async with running(None, harness, place) as kernel:
        session = await create(kernel)
        place.stuck = True

        ended = await kernel.call("kernel.sessions.end", {"id": session["id"]})

    assert ended["state"] == "ended"


async def test_an_agent_without_a_terminal_is_ended_by_its_harness_for_good() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        other = Connection()
        kernel.events.subscribe(other, [CHANGED], None)

        ended = await kernel.call("kernel.sessions.end", {"id": session["id"]})
        await anyio.wait_all_tasks_blocked()

        assert ended["state"] == "ended"
        assert harness.session(session["id"]).ended
        assert [event["payload"]["state"] for event in received(other)] == ["ended"]
        assert (await listed(kernel))[0]["state"] == "ended"


async def test_a_lost_agent_is_opened_again_to_end_it_and_leaves_the_others_recovered(
    tmp_path: Path,
) -> None:
    harness, place = FlakyHarness(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        first, second = await create(kernel), await create(kernel)
    harness.broken = {first["id"]}

    async with running(tmp_path, harness, place) as kernel:
        lost = await listed(kernel)
        error = await refusal(kernel, "kernel.sessions.end", {"id": first["id"]})
        harness.broken = set()
        ended = await kernel.call("kernel.sessions.end", {"id": first["id"]})

    assert [(s["state"], s["reason"]) for s in lost] == [
        ("unknown", "the harness could not open it: the transcript is unreadable"),
        ("idle", None),
    ]
    assert error.data["reason"] == "the agent did not end: the transcript is unreadable"
    assert ended["state"] == "ended"
    assert harness.sessions[first["id"]].ended
    assert not harness.sessions[second["id"]].ended

    async with running(tmp_path, harness, place) as kernel:
        assert [s["state"] for s in await listed(kernel)] == ["ended", "idle"]


async def test_a_conversation_is_not_resumed_while_its_other_agent_may_still_run(
    tmp_path: Path,
) -> None:
    harness, place = FlakyHarness(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        first, second = await create(kernel), await create(kernel)
        harness.session(first["id"]).play(Ends())
        harness.session(second["id"]).conversation_id = first["conversation"]
        harness.session(second["id"]).play(Takes("Go on."))
        await anyio.wait_all_tasks_blocked()
    harness.broken = {second["id"]}
    first_launch = harness.launches[first["id"]]

    async with running(tmp_path, harness, place) as kernel:
        lost = await listed(kernel)
        id = {"id": first["id"]}
        unknown = await refusal(kernel, "kernel.sessions.resume", id)
        not_resumed = harness.launches[first["id"]]
        harness.broken = set()
        runs = await refusal(kernel, "kernel.sessions.resume", id)
        harness.session(second["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        resumed = await kernel.call("kernel.sessions.resume", id)

    assert [s["state"] for s in lost] == ["interrupted", "unknown"]
    assert unknown.data == {
        "reason": "it is not known whether Fake 2 still runs this conversation: "
        "the harness could not open it: the transcript is unreadable",
        "id": first["id"],
        "other": second["id"],
    }
    assert not_resumed is first_launch
    assert runs.data["reason"] == "Fake 2 runs this conversation"
    assert resumed["state"] == "idle"
    assert harness.launches[first["id"]] is not first_launch


async def test_an_agent_that_cannot_be_followed_keeps_its_terminal_and_is_followed_again(
    tmp_path: Path,
) -> None:
    harness, place = FlakyHarness(capabilities=IN_A_TERMINAL), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Takes("Go on."))
        await anyio.wait_all_tasks_blocked()
    harness.broken = {session["id"]}
    launch, id = harness.launches[session["id"]], {"id": session["id"]}

    async with running(tmp_path, harness, place) as kernel:
        lost = await kernel.call("kernel.sessions.get", id)
        error = await refusal(kernel, "kernel.sessions.resume", id)
        terminals = await place.terminals()
        harness.broken = set()
        followed = await kernel.call("kernel.sessions.resume", id)

    assert lost["state"] == "unknown"
    assert error.data["reason"] == (
        "it is not known whether the agent still runs: "
        "the harness could not open it: the transcript is unreadable"
    )
    assert [(t.name, t.alive) for t in terminals] == [(session["terminal"], True)]
    assert followed["state"] == "working"
    assert harness.launches[session["id"]] is launch
    assert [t.name for t in await place.terminals()] == [session["terminal"]]


async def test_a_session_in_a_place_that_does_not_answer_is_resumed_once_it_does(
    tmp_path: Path,
) -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FlakyPlace()
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel)
    place.unreadable, id = True, {"id": session["id"]}

    async with running(tmp_path, harness, place) as kernel:
        lost = await kernel.call("kernel.sessions.get", id)
        error = await refusal(kernel, "kernel.sessions.resume", id)
        harness.session(session["id"]).play(Ends())
        await place.end(session["terminal"])
        place.unreadable = False
        resumed = await kernel.call("kernel.sessions.resume", id)

    assert (lost["state"], lost["reason"]) == (
        "unknown",
        "the place cannot be reached: the machine does not answer",
    )
    assert error.data["reason"].startswith("it is not known whether the agent still runs")
    assert resumed["state"] == "idle"
    assert "--resume" in harness.launches[session["id"]].environment["FAKE_COMMAND"]


async def test_a_failed_resume_releases_the_session_for_another_try(tmp_path: Path) -> None:
    class Failing(FakeHarness):
        failing = False

        async def launch(self, request: LaunchRequest, place: Place) -> Launch:
            if self.failing:
                raise ValueError("the program is missing")
            return await super().launch(request, place)

    harness = Failing()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = await create(kernel, kind="general")
        harness.session(session["id"]).play(Takes("x"))
        harness.failing = True
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        id = {"id": session["id"]}

        error = await refusal(kernel, "kernel.sessions.resume", id)
        between = await kernel.call("kernel.sessions.get", id)
        harness.failing = False
        resumed = await kernel.call("kernel.sessions.resume", id)

    assert error.data["reason"] == "the agent did not start: the program is missing"
    assert (between["state"], between["reason"]) == ("interrupted", error.data["reason"])
    assert resumed["state"] == "idle"


async def test_a_rename_while_the_agent_changes_state_is_kept(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = await create(kernel)
        lock = kernel.sessions._lock  # noqa: SLF001 - the test holds the store's lock to make the calls overlap
        async with anyio.create_task_group() as tasks, lock:
            params = {"id": session["id"], "name": "Renamed"}
            tasks.start_soon(kernel.call, "kernel.sessions.rename", params)
            await anyio.wait_all_tasks_blocked()
            harness.session(session["id"]).play(Takes("Go on."))
            await anyio.wait_all_tasks_blocked()
        await anyio.wait_all_tasks_blocked()

        assert (await listed(kernel))[0]["name"] == "Renamed"

    async with running(tmp_path, harness, FakePlace()) as kernel:
        assert (await listed(kernel))[0]["name"] == "Renamed"


def write_record_with_a_secret(path: Path) -> None:
    secret = {"launch": {"command": ["a"], "folder": "/", "environment": {"TOKEN": "s3cret"}}}
    path.write_text(json.dumps({"sessions": [{"id": "abc123", **secret}]}))


async def test_an_unreadable_record_is_logged_without_its_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write_record_with_a_secret(tmp_path / SESSIONS_FILE)

    with caplog.at_level(logging.WARNING):
        async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
            assert await listed(kernel) == []

    assert "abc123" in caplog.text
    assert "s3cret" not in caplog.text

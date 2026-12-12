import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import (
    HARNESSES,
    AgentState,
    Capabilities,
    Launch,
    LaunchRequest,
    Running,
    Usage,
)
from qoqpit.kernel.places import PLACES, Place, PlaceUnreachableError, TerminalInfo
from qoqpit.kernel.session_records import SESSIONS_FILE
from qoqpit.testing.fake_harness import Ends, FakeHarness, FakeSession, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests.sessions import CHANGED, IN_A_TERMINAL, create, listed, received, refusal, running

pytestmark = pytest.mark.anyio


def done(text: str) -> list[Takes | Says | Finishes]:
    return [Takes(text), Says("Done.", Usage("r1", "fake-small")), Finishes()]


async def test_a_session_is_listed_with_its_harness_state_and_a_second_client_sees_it(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        other = Connection()
        kernel.events.subscribe(other, [CHANGED, "kernel.sessions.removed"], None)

        session = await create(kernel)
        harness.session(session["id"]).play(Takes("Hello"))
        await anyio.wait_all_tasks_blocked()

        assert session["state"] == "idle"
        assert session["name"] == "Fake 1"
        assert session["conversation"] == f"conversation-{session['id']}"
        assert [s["state"] for s in await listed(kernel)] == ["working"]
        states = [event["payload"]["state"] for event in received(other)]
        assert states[0] == "starting"
        assert states[-2:] == ["idle", "working"]


async def test_a_first_message_is_given_to_the_agent_once_it_runs() -> None:
    harness = FakeHarness(answer=lambda _text: [Says("Done.", Usage("r1", "m")), Finishes()])
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel, message="Fix the test.")

        await anyio.wait_all_tasks_blocked()

        assert harness.session(session["id"]).received == ["Fix the test."]
        assert (await kernel.call("kernel.sessions.get", {"id": session["id"]}))["state"] == "idle"


async def test_after_a_restart_the_list_is_the_same_and_a_stopped_agent_is_interrupted(
    tmp_path: Path,
) -> None:
    harness, place = FakeHarness(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        kept = await create(kernel, name="Kept")
        stopped = await create(kernel)
        before = await listed(kernel)
    harness.session(stopped["id"]).play(Ends())

    async with running(tmp_path, harness, place) as kernel:
        after = await listed(kernel)

    unchanging = ("id", "name", "harness", "place", "folder", "conversation", "created")
    assert [[s[key] for key in unchanging] for s in after] == [
        [s[key] for key in unchanging] for s in before
    ]
    assert [s["name"] for s in after] == ["Kept", "Fake 1"]
    assert after[0]["state"] == "idle"
    assert (after[1]["state"], after[1]["reason"]) == ("interrupted", "the agent ended")
    assert kept["id"] != stopped["id"]


async def test_after_a_restart_a_session_whose_terminal_is_gone_is_interrupted(
    tmp_path: Path,
) -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        off = {"key": "kernel.sessions.autoResume", "value": False}
        await kernel.call("kernel.settings.set", off)
        session = await create(kernel)
    await place.end(session["terminal"])

    async with running(tmp_path, harness, place) as kernel:
        (after,) = await listed(kernel)

    assert (after["state"], after["reason"]) == ("interrupted", "the agent stopped")


async def test_after_a_restart_a_session_whose_harness_is_gone_is_unknown(
    tmp_path: Path,
) -> None:
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        await create(kernel)

    async with running(tmp_path, FakeHarness("other"), FakePlace()) as kernel:
        (after,) = await listed(kernel)

    assert (after["state"], after["reason"]) == (
        "unknown",
        "the harness fake is not available",
    )


async def test_resuming_an_interrupted_session_continues_its_own_conversation() -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FakePlace()
    async with running(None, harness, place) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        assert (await listed(kernel))[0]["state"] == "interrupted"

        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})

        assert resumed["state"] == "idle"
        assert resumed["conversation"] == session["conversation"]
        assert "--resume" in harness.launches[session["id"]].environment["FAKE_COMMAND"]
        assert [t.name for t in await place.terminals()] == [session["terminal"]]
        assert not harness.session(session["id"]).ended


async def test_resuming_is_refused_while_another_session_runs_its_conversation() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        first, second = await create(kernel), await create(kernel)
        harness.session(first["id"]).play(Ends())
        harness.session(second["id"]).conversation_id = first["conversation"]
        harness.session(second["id"]).play(*done("Go on."))
        await anyio.wait_all_tasks_blocked()

        error = await refusal(kernel, "kernel.sessions.resume", {"id": first["id"]})

        assert error.code == REFUSED
        assert error.data["reason"] == "Fake 2 runs this conversation"
        assert error.data["other"] == second["id"]


async def test_a_running_or_ended_session_or_one_without_resume_is_not_resumed() -> None:
    harness = FakeHarness(
        capabilities=Capabilities(terminal=False, resume=False, reports_state=True)
    )
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        id = {"id": session["id"]}
        reasons = [(await refusal(kernel, "kernel.sessions.resume", id)).data]
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        reasons.append((await refusal(kernel, "kernel.sessions.resume", id)).data)
        await kernel.call("kernel.sessions.end", id)
        reasons.append((await refusal(kernel, "kernel.sessions.resume", id)).data)

    assert [r["reason"] for r in reasons] == [
        "the session is running",
        "Fake cannot resume a conversation",
        "the session has ended",
    ]


async def test_ending_stops_the_agent_and_removing_deletes_the_ended_record(
    tmp_path: Path,
) -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel)
        id = {"id": session["id"]}
        not_yet = await refusal(kernel, "kernel.sessions.remove", id)

        ended = await kernel.call("kernel.sessions.end", id)

        assert ended["state"] == "ended"
        assert await place.terminals() == []
        assert [s["state"] for s in await listed(kernel)] == ["ended"]
        assert await kernel.call("kernel.sessions.end", id) == ended
        await kernel.call("kernel.sessions.remove", id)
        assert await listed(kernel) == []
    assert not_yet.data["reason"] == "only an ended session is removed"

    async with running(tmp_path, harness, place) as kernel:
        assert await listed(kernel) == []


async def test_sessions_created_at_the_same_moment_get_their_own_ids_names_and_terminals() -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FakePlace()
    async with running(None, harness, place) as kernel:
        async with anyio.create_task_group() as tasks:
            for _ in range(5):
                tasks.start_soon(create, kernel)
        sessions = await listed(kernel)

    assert len({s["id"] for s in sessions}) == 5
    assert sorted(s["name"] for s in sessions) == [f"Fake {n}" for n in range(1, 6)]
    assert len({s["terminal"] for s in sessions}) == 5
    assert len(await place.terminals()) == 5


async def test_a_renamed_session_keeps_its_name_after_a_restart(tmp_path: Path) -> None:
    harness, place = FakeHarness(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel)
        await kernel.call("kernel.sessions.rename", {"id": session["id"], "name": "Zażółć"})
        with pytest.raises(RpcError, match="Invalid params"):
            await kernel.call("kernel.sessions.rename", {"id": session["id"], "name": " "})

    async with running(tmp_path, harness, place) as kernel:
        assert [s["name"] for s in await listed(kernel)] == ["Zażółć"]


class FailingHarness(FakeHarness):
    async def launch(self, request: LaunchRequest, place: Place) -> Launch:
        raise ValueError(f"no fake agent here for {request.session} in {place.id}")


async def test_a_session_whose_agent_does_not_start_is_not_kept(tmp_path: Path) -> None:
    async with running(tmp_path, FailingHarness(), FakePlace()) as kernel:
        error = await refusal(
            kernel, "kernel.sessions.create", {"harness": "fake", "place": "fake", "folder": "/"}
        )

        assert error.code == REFUSED
        assert error.data["reason"].startswith("the agent did not start: no fake agent here")
        assert await listed(kernel) == []


async def test_an_unknown_harness_place_kind_or_session_is_refused() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        errors = [
            await refusal(kernel, "kernel.sessions.create", params)
            for params in (
                {"harness": "none", "place": "fake", "folder": "/"},
                {"harness": "fake", "place": "none", "folder": "/"},
                {"harness": "fake", "place": "fake", "folder": "/", "kind": "none"},
            )
        ]
        errors.append(await refusal(kernel, "kernel.sessions.get", {"id": "none"}))

    assert {error.code for error in errors} == {INVALID_PARAMS}
    assert [error.message for error in errors] == [
        "Unknown harness",
        "Unknown place",
        "Unknown agent kind",
        "Unknown session",
    ]


async def test_a_kind_of_agents_instructions_reach_the_launch() -> None:
    seen: list[str | None] = []

    class Noting(FakeHarness):
        async def launch(self, request: LaunchRequest, place: Place) -> Launch:
            seen.append(request.instructions)
            return await super().launch(request, place)

    async with running(None, Noting(), FakePlace()) as kernel:
        session = await create(kernel, kind="helpful-assistant")

    assert session["kind"] == "helpful-assistant"
    assert len(seen) == 1
    assert seen[0]


def add_a_broken_record(path: Path) -> None:
    stored = json.loads(path.read_text())
    stored["sessions"].append({"id": "broken"})
    path.write_text(json.dumps(stored))


def files_named_session(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir() if "session" in path.name)


async def test_the_records_are_kept_whole_and_an_unreadable_record_is_skipped(
    tmp_path: Path,
) -> None:
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        session = await create(kernel)
    add_a_broken_record(tmp_path / SESSIONS_FILE)

    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        assert [s["id"] for s in await listed(kernel)] == [session["id"]]
    assert files_named_session(tmp_path) == [SESSIONS_FILE]


async def test_a_message_to_a_session_whose_agent_is_not_running_is_refused() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()

        with pytest.raises(RpcError) as raised:
            await kernel.sessions.send(session["id"], "Hello?")

    assert raised.value.data["reason"] == "the session's agent is not running"


class UnreachablePlace(FakePlace):
    async def terminals(self) -> list[TerminalInfo]:
        raise PlaceUnreachableError("the machine is stopped")


async def test_after_a_restart_a_session_in_an_unreachable_place_is_unknown(
    tmp_path: Path,
) -> None:
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    async with running(tmp_path, harness, FakePlace()) as kernel:
        await create(kernel)

    async with running(tmp_path, harness, UnreachablePlace()) as kernel:
        (after,) = await listed(kernel)

    assert (after["state"], after["reason"]) == (
        "unknown",
        "the place cannot be reached: the machine is stopped",
    )


class BreakingSession(FakeSession):
    async def states(self) -> AsyncIterator[AgentState]:
        yield await self.state()
        raise RuntimeError("the transcript is unreadable")


class BreakingHarness(FakeHarness):
    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[FakeSession]:  # noqa: ARG002 - it reads nothing from the place
        assert running.launch.conversation is not None
        yield BreakingSession(running.session, running.launch.conversation, None)


async def test_a_session_whose_harness_fails_is_unknown_with_the_reason() -> None:
    async with running(None, BreakingHarness(), FakePlace()) as kernel:
        session = await create(kernel)
        await anyio.wait_all_tasks_blocked()

        after = await kernel.call("kernel.sessions.get", {"id": session["id"]})

    assert (after["state"], after["reason"]) == (
        "unknown",
        "the harness failed: the transcript is unreadable",
    )


class NoResumeHarness(FakeHarness):
    async def launch(self, request: LaunchRequest, place: Place) -> Launch:
        if request.resume is not None:
            raise ValueError("the conversation is gone")
        return await super().launch(request, place)


async def test_a_resume_that_fails_leaves_the_session_interrupted_with_the_reason() -> None:
    harness = NoResumeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()

        error = await refusal(kernel, "kernel.sessions.resume", {"id": session["id"]})
        after = await kernel.call("kernel.sessions.get", {"id": session["id"]})

    assert error.data["reason"] == "the agent did not start: the conversation is gone"
    assert (after["state"], after["reason"]) == ("interrupted", error.data["reason"])


async def test_a_session_is_created_only_while_the_kernel_runs() -> None:
    kernel = Kernel()
    kernel.contributions.add(HARNESSES, "test", FakeHarness())
    kernel.contributions.add(PLACES, "test", FakePlace())

    error = await refusal(
        kernel, "kernel.sessions.create", {"harness": "fake", "place": "fake", "folder": "/"}
    )

    assert error.data["reason"].endswith("sessions are opened only while the kernel runs")
    assert await listed(kernel) == []

"""Resuming interrupted sessions: why one cannot be resumed now, and the sessions whose
agents ran when the kernel or their machine stopped, resumed by themselves once each."""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Launch, LaunchRequest, Login
from qoqpit.kernel.place_lifecycle import ManagedPlace
from qoqpit.kernel.places import PLACES, CommandResult, Place
from qoqpit.testing.fake_harness import Ends, FakeHarness, Takes
from qoqpit.testing.place_lifecycle import FakeManagedPlace
from qoqpit.testing.places import FakePlace
from tests.chats import chat
from tests.messages import answering, key, listed, message
from tests.sessions import CHANGED, IN_A_TERMINAL, create, received, refusal, running

pytestmark = pytest.mark.anyio

AUTO_RESUME = "kernel.sessions.autoResume"
STARTED_AGAIN = "The agent was started again in this conversation."
PROBE = ("probe-login",)


class Resuming(FakeHarness):
    """A harness that notes every resume, and fails those of the sessions in `failing`."""

    def __init__(self, **options: Any) -> None:
        super().__init__(**({"capabilities": IN_A_TERMINAL} | options))
        self.resumed: list[str] = []
        self.failing: set[str] = set()

    async def launch(self, request: LaunchRequest, place: Place) -> Launch:
        if request.resume is not None:
            self.resumed.append(request.session)
            if request.session in self.failing:
                raise ValueError("the conversation is gone")
        return await super().launch(request, place)


class ChangingPlace(FakePlace):
    """A place whose folders can go and whose harness login can be lost."""

    receives_login = False

    def __init__(self) -> None:
        super().__init__()
        self.gone: set[str] = set()
        self.signed_in = True

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if folder in self.gone:
            raise FileNotFoundError(folder)
        if tuple(command) == PROBE:
            return CommandResult(0 if self.signed_in else 1, b"", b"", timed_out=False)
        return await super().run(command, time_limit, folder)


async def get(kernel: Kernel, id: str) -> dict[str, Any]:
    session: dict[str, Any] = await kernel.call("kernel.sessions.get", {"id": id})
    return session


async def settled(kernel: Kernel, id: str, state: str) -> dict[str, Any]:
    """The session once it is in `state`, which it must reach within five seconds."""
    with anyio.fail_after(5):
        while (session := await get(kernel, id))["state"] != state:  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.02)
    return session


async def checked(kernel: Kernel, id: str) -> dict[str, Any]:
    """The interrupted session once its place was asked what a resume needs."""
    await get(kernel, id)
    await anyio.wait_all_tasks_blocked()
    return await get(kernel, id)


def notices(page: dict[str, Any]) -> list[str]:
    return [event["text"] for event in page["events"] if event["kind"] == "notice"]


async def test_a_resumed_session_notes_it_in_its_chat_before_it_is_shown_running() -> None:
    harness, place = Resuming(), FakePlace()
    async with running(None, harness, place) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Ends())
        await settled(kernel, session["id"], "interrupted")
        watcher = Connection()
        kernel.events.subscribe(watcher, [CHANGED, "kernel.sessions.chat.changed"], None)
        await kernel.call("kernel.sessions.resume", {"id": session["id"]})

    shown = [
        event["payload"].get("state") or event["payload"]["event"]["text"]
        for event in received(watcher)
    ]
    assert shown.index(STARTED_AGAIN) < shown.index("idle")


async def test_a_session_whose_agent_stopped_while_the_kernel_was_away_is_resumed_once(
    tmp_path: Path,
) -> None:
    harness, place = Resuming(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel)
    id = session["id"]
    await place.end(session["terminal"])

    async with running(tmp_path, harness, place) as kernel:
        resumed = await settled(kernel, id, "idle")
        page = await chat(kernel, id)
    async with running(tmp_path, harness, place) as kernel:
        still = await settled(kernel, id, "idle")

    assert harness.resumed == [id]
    assert resumed["conversation"] == still["conversation"] == session["conversation"]
    assert harness.session(id).received == []
    assert notices(page) == [STARTED_AGAIN]


async def test_a_session_that_stopped_by_itself_or_failed_to_resume_is_left_alone(
    tmp_path: Path,
) -> None:
    harness, place = Resuming(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        done, failing = await create(kernel), await create(kernel)
        harness.session(done["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
    await place.end(failing["terminal"])
    harness.failing = {failing["id"]}

    async with running(tmp_path, harness, place) as kernel:
        await anyio.wait_all_tasks_blocked()
        first = [await get(kernel, done["id"]), await get(kernel, failing["id"])]
    async with running(tmp_path, harness, place) as kernel:
        await anyio.wait_all_tasks_blocked()
        second = [await get(kernel, done["id"]), await get(kernel, failing["id"])]

    assert harness.resumed == [failing["id"]]
    assert [s["state"] for s in first + second] == ["interrupted"] * 4
    assert first[1]["reason"] == "the agent did not start: the conversation is gone"
    assert "resumeRefused" not in first[1]


async def test_with_the_setting_off_an_interrupted_session_waits_for_the_person(
    tmp_path: Path,
) -> None:
    harness, place = Resuming(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        await kernel.call("kernel.settings.set", {"key": AUTO_RESUME, "value": False})
        session = await create(kernel)
    await place.end(session["terminal"])

    async with running(tmp_path, harness, place) as kernel:
        await anyio.wait_all_tasks_blocked()
        interrupted = await get(kernel, session["id"])
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})

    assert interrupted["state"] == "interrupted"
    assert "resumeRefused" not in interrupted
    assert resumed["state"] == "idle"
    assert harness.resumed == [session["id"]]


def managed(kernel: Kernel, harness: FakeHarness, id: str = "fake") -> FakeManagedPlace:
    def changed(place: ManagedPlace) -> None:
        kernel.phase_changed(place)

    place = FakeManagedPlace(id, "Fake place", changed)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", place)
    return place


async def test_a_machine_that_starts_again_resumes_the_sessions_that_ran_on_it() -> None:
    kernel, harness = Kernel(), Resuming()
    place = managed(kernel, harness)
    await place.settle("running")
    async with kernel.running():
        ran, done = await create(kernel), await create(kernel)
        harness.session(done["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        await place.settle("stopped")
        stopped = await get(kernel, ran["id"])
        refused = await refusal(kernel, "kernel.sessions.resume", {"id": ran["id"]})
        await place.settle("running")
        await settled(kernel, ran["id"], "idle")
        await place.settle("stopped")
        await place.settle("running")
        await settled(kernel, ran["id"], "idle")
        left = await get(kernel, done["id"])

    assert (stopped["state"], stopped["reason"]) == ("interrupted", "the machine is stopped")
    assert stopped["resumeRefused"] == "the machine is stopped"
    assert refused.data["reason"] == "the machine is stopped"
    assert harness.resumed == [ran["id"], ran["id"]]
    assert left["state"] == "interrupted"


async def test_messages_that_waited_reach_a_resumed_session_once_in_their_order() -> None:
    kernel, harness = Kernel(), answering()
    local = managed(kernel, harness, "local")
    await local.settle("running")
    async with kernel.running():
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        await local.settle("stopped")
        for text in ("First.", "Second."):
            await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text=text)
        queued = await listed(kernel, worker["id"])
        await local.settle("running")
        await settled(kernel, worker["id"], "idle")
        await anyio.wait_all_tasks_blocked()
        delivered = await listed(kernel, worker["id"])
        page = await chat(kernel, worker["id"])

    assert [m["state"] for m in queued] == ["queued", "queued"]
    assert [(m["state"], m["offers"]) for m in delivered] == [("delivered", 1)] * 2
    given = [e["text"].split("\n")[-1] for e in page["events"] if e["sender"]["kind"] == "session"]
    assert given == ["First.", "Second."]
    assert [text.split("\n")[-1] for text in harness.session(worker["id"]).received] == given


async def test_an_interrupted_session_says_why_it_cannot_be_resumed() -> None:
    harness = Resuming(login=Login(probe=PROBE))
    place = ChangingPlace()
    async with running(None, harness, place) as kernel:
        shared, other = await create(kernel), await create(kernel)
        harness.session(other["id"]).conversation_id = shared["conversation"]
        harness.session(other["id"]).play(Takes("Go on."))
        await anyio.wait_all_tasks_blocked()
        harness.session(shared["id"]).play(Ends())
        runs = await checked(kernel, shared["id"])
        harness.session(other["id"]).play(Ends())
        free = await checked(kernel, shared["id"])

        moved = await create(kernel, folder="/moved")
        harness.session(moved["id"]).play(Ends())
        place.gone.add("/moved")
        folder = await checked(kernel, moved["id"])

        signed_out = await create(kernel, folder="/signed-out")
        harness.session(signed_out["id"]).play(Ends())
        place.signed_in = False
        login = await checked(kernel, signed_out["id"])
        refused = await refusal(kernel, "kernel.sessions.resume", {"id": signed_out["id"]})

    assert runs["resumeRefused"] == "Fake 2 runs this conversation"
    assert "resumeRefused" not in free
    assert folder["resumeRefused"] == "the folder /moved is gone"
    assert login["resumeRefused"] == (
        "Fake is not signed in in Fake place and this place cannot receive a carried login"
    )
    assert refused.data["reason"] == f"the agent did not start: {login['resumeRefused']}"
    assert harness.resumed == []

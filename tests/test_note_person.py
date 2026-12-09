"""The person's notes through the public API: a version the person writes, named as the
person's, refused when the note moved on and refusing an agent's write based on an older
one; the sessions that hold the note told once that the person changed it, an interrupted
one once it is resumed of the newest version, whether or not the kernel types to its agent;
and a note the person starts for a session, whose agent is told it exists."""

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import TerminalInputSession
from qoqpit.kernel.note_notices import TELL_EVERY
from qoqpit.kernel.notes import edited
from qoqpit.kernel.session_records import now
from qoqpit.testing import fake_harness
from qoqpit.testing.fake_harness import Ends, FakeHarness, FakeSession, Takes
from qoqpit.testing.places import FakePlace
from tests.messages import answering, key, place
from tests.sessions import create, refusal, running

pytestmark = pytest.mark.anyio

PLAN = "<h1>Plan</h1><p>Read the code.</p>"
TOLD = "[The person changed the note"
BY_PERSON = (TOLD, "[The person started", "[The person restored")


async def notes(kernel: Kernel, method: str, **params: Any) -> Any:
    return await kernel.call(f"kernel.notes.{method}", params)


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def harness() -> FakeHarness:
    return answering()


def told(harness: FakeHarness, session: str) -> list[str]:
    """What the session's agent was given about notes the person changed or started."""
    return [text for text in harness.session(session).received if text.startswith(BY_PERSON)]


def a_minute_later(kernel: Kernel) -> None:
    """The notices' clock moves past the time in which a holder is told once."""
    kernel.notes.notices.clock = lambda: now() + timedelta(seconds=TELL_EVERY)


async def given(harness: FakeHarness, session: str, count: int) -> list[str]:
    """What the session's agent was told, once it was told `count` times; the notice is
    given in the background, after a write the kernel keeps in a thread."""
    with anyio.fail_after(5):
        while True:
            if len(found := told(harness, session)) >= count:
                await anyio.wait_all_tasks_blocked()
                return found
            await anyio.sleep(0.01)


async def chat_when(
    kernel: Kernel, session: str, done: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    """The session's conversation once `done` holds for it; the kernel keeps a turn, and a
    notice kept waiting, in a thread, which `anyio.wait_all_tasks_blocked` does not wait
    for."""
    with anyio.fail_after(5):
        while True:
            chat: dict[str, Any] = await kernel.call("kernel.sessions.chat", {"id": session})
            if done(chat):
                return chat
            await anyio.sleep(0.01)


async def interrupted(kernel: Kernel, session: str) -> None:
    """Once the session's agent ended: the kernel lets it go after it kept the end of its
    conversation in a thread, so until then a notice would still be sent to it."""
    with anyio.fail_after(5):
        while True:
            info = await kernel.call("kernel.sessions.get", {"id": session})
            if info["state"] == "interrupted":
                return
            await anyio.sleep(0.01)


async def kept(kernel: Kernel, session: str) -> list[dict[str, Any]]:
    """The session's waiting messages, once its kept notice is among them."""
    chat = await chat_when(kernel, session, lambda c: bool(c["waiting"]))
    waiting: list[dict[str, Any]] = chat["waiting"]
    return waiting


async def test_the_persons_write_is_a_version_of_the_person_and_holders_are_told_once(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        worker = (await create(kernel, place="local", name="Worker"))["id"]
        ended = (await create(kernel, place="local", name="Ended"))["id"]
        other = (await create(kernel, place="local", name="Other"))["id"]
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        for holder in (worker, ended):
            await notes(kernel, "attach", id="plan", session=holder)
        await kernel.call("kernel.sessions.end", {"id": ended})

        written = await notes(
            kernel, "write", id="plan", content="<p>Mine.</p>", base=1, person=True
        )

        assert (written["version"], written["writer"], written["person"]) == (2, None, True)
        versions = (await notes(kernel, "versions", id="plan"))["versions"]
        assert [(v["version"], v["writer"], v["person"]) for v in versions] == [
            (1, planner, False),
            (2, None, True),
        ]
        assert (await notes(kernel, "get", id="plan", version=2))["person"] is True
        notice = (
            '[The person changed the note "Plan" (plan); it is at version 2. Show it with '
            '"$QOQPIT_MESSAGES/qoqpit-note" show plan before you write it again.]'
        )
        assert await given(harness, planner, 1) == await given(harness, worker, 1) == [notice]
        assert told(harness, other) == []
        chat = await chat_when(
            kernel, worker, lambda c: any(e["text"] == notice for e in c["events"])
        )
        (shown,) = [e for e in chat["events"] if e["text"] == notice]
        assert shown["sender"]["kind"] == "kernel"

        await notes(kernel, "write", key=key(local, planner), id="plan", content="<p>A</p>", base=2)
        await anyio.sleep(0.2)

        assert told(harness, worker) == [notice]
        listed = (await notes(kernel, "list", session=planner))["notes"]
        assert [(n["version"], n["writer"], n["person"]) for n in listed] == [(3, planner, False)]


async def test_a_holder_at_work_is_told_once_of_saves_it_has_not_taken_yet(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        agent = harness.session(planner)
        agent.play(Takes("Work."))
        await anyio.wait_all_tasks_blocked()

        await notes(kernel, "write", id="plan", content="<p>1</p>", base=1, person=True)
        await notes(kernel, "write", id="plan", content="<p>2</p>", base=2, person=True)
        first = await given(harness, planner, 1)
        await notes(kernel, "write", id="plan", content="<p>3</p>", base=3, person=True)
        await anyio.sleep(0.2)

        assert told(harness, planner) == first == [edited(await kernel.notes.read("plan", 2))]
        chat = await kernel.call("kernel.sessions.chat", {"id": planner})
        waiting = [e["id"] for e in chat["waiting"] if e["text"].startswith(TOLD)]
        assert waiting == ["note-plan.2"]


async def test_an_interrupted_holder_keeps_one_notice_of_the_newest_version_once(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        ended = (await create(kernel, place="local", name="Ended"))["id"]
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        await notes(kernel, "attach", id="plan", session=ended)
        await kernel.call("kernel.sessions.end", {"id": ended})
        harness.session(planner).play(Ends())
        await interrupted(kernel, planner)

        await notes(kernel, "write", id="plan", content="<p>1</p>", base=1, person=True)
        await notes(kernel, "write", id="plan", content="<p>2</p>", base=2, person=True)

        waiting = [(e["id"], e["sender"]["kind"]) for e in await kept(kernel, planner)]
        assert waiting == [("note-plan.3", "kernel")]
        assert (await kernel.call("kernel.sessions.chat", {"id": ended}))["waiting"] == []

        await kernel.call("kernel.sessions.resume", {"id": planner})
        notice = edited(await kernel.notes.read("plan", 3))
        assert await given(harness, planner, 1) == [notice]
        await anyio.sleep(0.2)
        assert told(harness, planner) == [notice]
        assert told(harness, ended) == []


class Untyped(FakeSession):
    """A stand-in for an agent the kernel does not type to: it is given each message."""

    try_input = None  # type: ignore[assignment]  # no terminal input, so no TerminalInputSession
    input_history = None  # type: ignore[assignment]  # no terminal input, so no TerminalInputSession


async def test_an_agent_the_kernel_does_not_type_to_is_given_the_kept_notice_once_resumed(
    tmp_path: Path, harness: FakeHarness, local: FakePlace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake_harness, "FakeSession", Untyped)
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        assert not isinstance(harness.session(planner), TerminalInputSession)
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        harness.session(planner).play(Ends())
        await interrupted(kernel, planner)
        await notes(kernel, "write", id="plan", content="<p>1</p>", base=1, person=True)
        await notes(kernel, "write", id="plan", content="<p>2</p>", base=2, person=True)
        assert [e["id"] for e in await kept(kernel, planner)] == ["note-plan.3"]

        await kernel.call("kernel.sessions.resume", {"id": planner})
        first = edited(await kernel.notes.read("plan", 3))
        assert await given(harness, planner, 1) == [first]
        chat = await chat_when(
            kernel, planner, lambda c: any(e["text"] == first for e in c["events"])
        )
        assert not chat["waiting"]
        assert [e["text"] for e in chat["events"]].count(first) == 1

        a_minute_later(kernel)
        await notes(kernel, "write", id="plan", content="<p>3</p>", base=3, person=True)
        later = edited(await kernel.notes.read("plan", 4))
        assert await given(harness, planner, 2) == [first, later]


async def test_the_person_and_an_agent_are_each_refused_a_write_based_on_an_older_version(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        mine = key(local, planner)
        await notes(kernel, "create", key=mine, title="Plan", content=PLAN)
        await notes(kernel, "write", key=mine, id="plan", content="<p>Agent.</p>", base=1)

        stale = await refusal(
            kernel,
            "kernel.notes.write",
            {"id": "plan", "content": "<p>Person.</p>", "base": 1, "person": True},
        )
        assert stale.data["version"] == "2"
        assert 'written by session "Planner"' in stale.data["reason"]
        assert told(harness, planner) == []

        kept = await notes(
            kernel, "write", id="plan", content="<p>Person.</p>", base=2, person=True
        )
        assert (kept["version"], kept["person"], kept["content"]) == (3, True, "<p>Person.</p>")
        before = await notes(kernel, "get", id="plan", version=2)
        assert before["content"] == "<p>Agent.</p>"

        late = await refusal(
            kernel,
            "kernel.notes.write",
            {"key": mine, "id": "plan", "content": "<p>Agent again.</p>", "base": 2},
        )
        assert late.data["version"] == "3"
        assert "written by the person at" in late.data["reason"]
        assert (await notes(kernel, "get", id="plan"))["content"] == "<p>Person.</p>"
        keyed = await refusal(
            kernel,
            "kernel.notes.write",
            {"key": mine, "id": "plan", "content": "<p>x</p>", "base": 3, "person": True},
        )
        assert keyed.data["reason"] == "the person writes without a session's key"


async def test_a_note_the_person_starts_is_held_by_the_session_whose_agent_is_told(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        worker = (await create(kernel, place="local", name="Worker"))["id"]

        started = await notes(
            kernel,
            "create",
            title="Release checks",
            content="<h1>Release checks</h1>",
            session=planner,
            person=True,
        )

        assert (started["id"], started["holders"], started["version"]) == (
            "release-checks",
            [planner],
            1,
        )
        assert (started["writer"], started["person"]) == (None, True)
        assert await given(harness, planner, 1) == [
            (
                '[The person started the note "Release checks" (release-checks) for this '
                'session. Show it with "$QOQPIT_MESSAGES/qoqpit-note" show release-checks '
                "before you write it.]"
            )
        ]
        assert told(harness, worker) == []
        written = await notes(
            kernel,
            "write",
            key=key(local, planner),
            id="release-checks",
            content="<h1>Release checks</h1><p>Run the tests.</p>",
            base=1,
        )
        assert (written["version"], written["writer"], written["holders"]) == (
            2,
            planner,
            [planner],
        )
        by_client = await notes(kernel, "create", title="Loose", content="<p>x</p>")
        assert (by_client["person"], by_client["holders"]) == (False, [])

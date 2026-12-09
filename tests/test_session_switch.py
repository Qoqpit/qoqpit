"""Switching a session's agent to another harness, on two fake harnesses: the same session
goes on in a new conversation of the other harness, pointed at the earlier one in a file of
its place; the messages waiting for it are given once to the new agent, in order; a switch
refused or failed at each step leaves the earlier agent, resumable; a fork switches as any
session, without another copy; and a kernel that stops at each step finishes or undoes it
when it starts again."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import anyio
import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_setup import HarnessSetup
from qoqpit.kernel.harnesses import HARNESSES, HarnessError, LaunchRequest
from qoqpit.kernel.places import PLACES, Place
from qoqpit.kernel.session_end import handover_launch
from qoqpit.kernel.session_records import Switch, now
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.switch_records import CONVERSATION
from qoqpit.testing.fake_copying import CopyingFakeHarness
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat, send, usage
from tests.messages import key, place
from tests.sessions import create, refusal

pytestmark = pytest.mark.anyio

TOOK_OVER = "Other took over from Fake"
SWITCHED = "notice-switched-"


class Refusing(FakeHarness):
    """A harness whose launches fail, as one whose program is missing."""

    async def launch(self, request: LaunchRequest, place: Place) -> Any:  # noqa: ARG002 - it fails before reading them
        raise ValueError("the program other was not found")


def harnesses() -> tuple[FakeHarness, FakeHarness]:
    second = FakeHarness("other", "Other", answer=lambda _: [Finishes()], own_event_ids=True)
    return FakeHarness(), second


@asynccontextmanager
async def kernel_of(
    first: FakeHarness, second: FakeHarness, local: FakePlace, data: Path | None = None
) -> AsyncIterator[Kernel]:
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", first)
    kernel.contributions.add(HARNESSES, "test", second)
    kernel.contributions.add(PLACES, "test", local)
    async with kernel.running():
        yield kernel


async def settled() -> None:
    await anyio.wait_all_tasks_blocked()


async def info(kernel: Kernel, id: str) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call("kernel.sessions.get", {"id": id})
    return found


async def switch(kernel: Kernel, id: str, harness: str = "other", **more: Any) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call(
        "kernel.sessions.switch", {"id": id, "harness": harness, **more}
    )
    await settled()
    return found


async def answered(
    kernel: Kernel, first: FakeHarness, text: str, name: str = "Release notes"
) -> str:
    """A session on the first harness that was asked `text` and answered it."""
    id: str = (await create(kernel, place="local", name=name))["id"]
    agent = first.session(id)
    agent.play(Takes(text), Says(f"Done: {text}", usage("r1")), Finishes())
    await settled()
    return id


async def drained(kernel: Kernel, id: str) -> dict[str, Any]:
    """The session's chat, once nothing waits in it."""
    with anyio.fail_after(5):
        while (page := await chat(kernel, id))["waiting"]:  # noqa: ASYNC110 - the chat is polled
            await anyio.sleep(0.05)
    return page


def said(page: dict[str, Any]) -> list[tuple[str, str]]:
    return [(e["sender"]["kind"], e["text"]) for e in page["events"] if e["kind"] != "tool"]


async def test_the_same_session_goes_on_in_a_new_conversation_of_the_other_harness() -> None:
    first, second = harnesses()
    local = place()
    async with kernel_of(first, second, local) as kernel:
        id = await answered(kernel, first, "Prepare the notes.")
        before = await info(kernel, id)
        after = await switch(kernel, id)
        await send(kernel, id, "Add a paragraph.")
        await settled()
        page = await chat(kernel, id)
        listed = (await kernel.call("kernel.sessions.list"))["sessions"]
        groups = await kernel.call("kernel.sessionGroups.list")

    kept = {"id", "name", "kind", "folder", "place", "created", "namedBy"}
    assert {name: after[name] for name in kept} == {name: before[name] for name in kept}
    assert (after["harness"], after["state"]) == ("other", "idle")
    assert "--resume" not in second.launches[id].command
    assert "switch" not in after
    assert first.session(id).ended
    assert [session["id"] for session in listed] == [id]
    assert id in str(groups)
    assert said(page) == [
        ("person", "Prepare the notes."),
        ("agent", "Done: Prepare the notes."),
        ("kernel", TOOK_OVER),
        ("person", "Add a paragraph."),
    ]
    assert second.session(id).received == ["Add a paragraph."]
    folder = f"{local.LAUNCHES}/{handover_launch(id)}"
    earlier = local.files[f"{folder}/{CONVERSATION}"].data.decode()
    assert "Prepare the notes." in earlier
    assert "Done: Prepare the notes." in earlier
    instructions = second.launches[id].environment["FAKE_INSTRUCTIONS"]
    assert f"{folder}/{CONVERSATION}" in instructions
    assert before["conversation"] in instructions
    assert "Prepare the notes." not in instructions


async def test_the_choices_offer_the_harnesses_that_can_start_here_and_say_why_not() -> None:
    first, second = harnesses()
    third = FakeHarness("third", "Third")
    third.setup = HarnessSetup(installed=True, login=False)
    kernel = Kernel()
    for harness in (first, second, third):
        kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", place())
    async with kernel.running():
        id = await answered(kernel, first, "Hello")
        # Why: the reply's model is kept once its usage is counted, which may come later.
        with anyio.fail_after(5):
            while (await info(kernel, id))["answered"] is None:  # noqa: ASYNC110 - it is polled
                await anyio.sleep(0.05)
        offered = await kernel.call("kernel.sessions.switchChoices", {"id": id})
        refused = await refusal(kernel, "kernel.sessions.switch", {"id": id, "harness": "third"})

    assert offered["choices"][:3] == [
        # The current agent shows the model that wrote its newest reply.
        {"harness": "fake", "name": "Fake", "current": True, "model": "fake-small", "reason": None},
        {"harness": "other", "name": "Other", "current": False, "model": None, "reason": None},
        {
            "harness": "third",
            "name": "Third",
            "current": False,
            "model": None,
            "reason": "Not signed in on this computer",
        },
    ]
    assert offered["reason"] is None
    assert refused.code == REFUSED
    assert refused.data == {"reason": "Not signed in on this computer", "id": id}


async def test_a_working_agent_is_switched_only_with_consent_and_its_messages_go_once() -> None:
    first, second = harnesses()
    local = place()
    async with kernel_of(first, second, local) as kernel:
        sender = await answered(kernel, first, "Warm up", "Build checks")
        id = (await create(kernel, place="local", name="Release notes"))["id"]
        agent = first.session(id)
        agent.play(Takes("Prepare the notes."))
        await settled()
        await send(kernel, id, "First, from the person.")
        sent = {"key": key(local, sender), "to": id, "text": "Second, from a session."}
        await kernel.call("kernel.messages.send", sent)
        await settled()
        waiting = (await chat(kernel, id))["waiting"]
        refused = await refusal(kernel, "kernel.sessions.switch", {"id": id, "harness": "other"})
        unchanged = await info(kernel, id)
        await switch(kernel, id, stopWork=True)
        page = await drained(kernel, id)
        messages = (await kernel.call("kernel.messages.list", {"session": id}))["messages"]

    assert len(waiting) == 2
    assert waiting[0]["text"] == "First, from the person."
    assert refused.data == {"reason": "its agent is working; switching ends its work", "id": id}
    assert (unchanged["harness"], unchanged["state"]) == ("fake", "working")
    given = second.session(id).received
    assert len(given) == 2
    assert given[0] == "First, from the person."
    assert "Second, from a session." in given[1]
    assert page["waiting"] == []
    assert [text for kind, text in said(page) if kind != "agent"][:3] == [
        "Prepare the notes.",
        TOOK_OVER,
        "First, from the person.",
    ]
    states = [m["state"] for m in messages if m["text"] == "Second, from a session."]
    assert states == ["delivered"]


async def test_a_switch_is_refused_when_the_session_cannot_be_switched_now() -> None:
    first, second = harnesses()
    async with kernel_of(first, second, place()) as kernel:
        id = await answered(kernel, first, "Hello")
        same = await refusal(kernel, "kernel.sessions.switch", {"id": id, "harness": "fake"})
        unknown = await refusal(kernel, "kernel.sessions.switch", {"id": id, "harness": "gone"})
        await kernel.call("kernel.sessions.sleep", {"id": id})
        await settled()
        asleep = await refusal(kernel, "kernel.sessions.switch", {"id": id, "harness": "other"})
        offered = await kernel.call("kernel.sessions.switchChoices", {"id": id})
        await kernel.call("kernel.sessions.wake", {"id": id})
        await settled()
        await kernel.call("kernel.sessions.end", {"id": id})
        ended = await refusal(kernel, "kernel.sessions.switch", {"id": id, "harness": "other"})

    assert same.data == {"reason": "the session already runs Fake", "id": id}
    assert unknown.code == INVALID_PARAMS
    assert asleep.data == {"reason": "the session sleeps or is about to; wake it first", "id": id}
    assert offered["reason"] == "The session sleeps or is about to; wake it first"
    assert ended.data == {"reason": "the session has ended", "id": id}


async def test_a_side_chat_keeps_its_agent_and_a_switch_of_its_session_leaves_it_open() -> None:
    first, (_, second) = CopyingFakeHarness(), harnesses()
    async with kernel_of(first, second, place()) as kernel:
        id = await answered(kernel, first, "Prepare the notes.")
        side = (await kernel.call("kernel.sideChats.open", {"id": id}))["chat"]["id"]
        await settled()
        launched = first.launches[side]
        asked = {"id": side, "harness": "other"}
        refused = await refusal(kernel, "kernel.sessions.switch", asked)
        offered = await kernel.call("kernel.sessions.switchChoices", {"id": side})
        after = await switch(kernel, id)
        kept = await info(kernel, side)
        listing = (await kernel.call("kernel.sideChats.list"))["sideChats"]

    reason = "a side chat keeps the agent it was opened with"
    assert refused.data == {"reason": reason, "id": side}
    assert offered["reason"] == "A side chat keeps the agent it was opened with"
    assert after["harness"] == "other"
    assert (kept["harness"], kept["state"]) == ("fake", "idle")
    assert first.launches[side] is launched
    assert not first.session(side).ended
    assert side not in second.launches
    assert [(each["session"], each["chat"]["id"]) for each in listing] == [(id, side)]


@pytest.mark.parametrize("other", [FakeHarness, CopyingFakeHarness])
async def test_a_fork_switches_as_any_session_without_another_copy(
    other: type[FakeHarness],
) -> None:
    first = CopyingFakeHarness()
    second = other("other", "Other", answer=lambda _: [Finishes()], own_event_ids=True)
    async with kernel_of(first, second, place()) as kernel:
        id = await answered(kernel, first, "Prepare the notes.")
        fork = (await kernel.call("kernel.sessions.fork", {"id": id}))["id"]
        await settled()
        after = await switch(kernel, fork)
        original = await info(kernel, id)

    assert (after["harness"], after["state"]) == ("other", "idle")
    assert "switch" not in after
    assert after["fork"]["session"] == id
    assert [request.session for request, _ in first.copies] == [fork]
    assert getattr(second, "copies", []) == []
    assert "--resume" not in second.launches[fork].command
    assert first.session(fork).ended
    assert (original["harness"], original["state"]) == ("fake", "idle")
    assert not first.session(id).ended


async def test_an_agent_that_does_not_end_leaves_the_session_as_it_was() -> None:
    first, second = harnesses()
    async with kernel_of(first, second, place()) as kernel:
        id = await answered(kernel, first, "Hello")

        async def stuck() -> None:
            raise HarnessError("it would not stop")

        first.session(id).end = stuck  # type: ignore[method-assign]  # the agent's end fails
        refused = await refusal(kernel, "kernel.sessions.switch", {"id": id, "harness": "other"})
        await settled()
        after = await info(kernel, id)

    assert refused.data == {"reason": "the agent did not end: it would not stop", "id": id}
    assert (after["harness"], after["state"]) == ("fake", "idle")
    assert "switch" not in after
    assert not first.session(id).ended


async def test_a_new_agent_that_does_not_start_leaves_the_earlier_one_resumable() -> None:
    first, refusing = FakeHarness(answer=lambda _: [Finishes()]), Refusing("other", "Other")
    local = place()
    async with kernel_of(first, refusing, local) as kernel:
        id = await answered(kernel, first, "Hello")
        before = await info(kernel, id)
        first.session(id).play(Takes("Go on."))
        await send(kernel, id, "Waiting for the agent.")
        refused = await refusal(
            kernel, "kernel.sessions.switch", {"id": id, "harness": "other", "stopWork": True}
        )
        await settled()
        failed = await info(kernel, id)
        waiting = (await chat(kernel, id))["waiting"]
        await kernel.call("kernel.sessions.resume", {"id": id})
        await settled()
        resumed = await info(kernel, id)
        page = await chat(kernel, id)

    assert refused.code == REFUSED
    assert refused.data["reason"] == "Other did not start: the program other was not found"
    assert (failed["harness"], failed["state"]) == ("fake", "interrupted")
    assert failed["conversation"] == before["conversation"]
    assert failed["switch"] == {
        "harness": "other",
        "name": "Other",
        "previous": "fake",
        "previousName": "Fake",
        "state": "failed",
        "asked": failed["switch"]["asked"],
        "reason": "the program other was not found",
    }
    assert failed.get("resumeRefused") is None
    assert [row["text"] for row in waiting] == ["Waiting for the agent."]
    assert (resumed["harness"], resumed["conversation"]) == ("fake", before["conversation"])
    assert "switch" not in resumed
    assert first.session(id).received.count("Waiting for the agent.") == 1
    assert page["waiting"] == []
    assert f"{local.LAUNCHES}/{handover_launch(id)}/{CONVERSATION}" not in local.files


async def test_an_unreadable_transcript_stops_the_switch_with_the_earlier_agent_resumable() -> None:
    first, second = harnesses()
    async with kernel_of(first, second, place()) as kernel:
        id = await answered(kernel, first, "Hello")
        agent = first.session(id)
        agent.play(Takes("Go on."))
        await send(kernel, id, "Typed while it works.")

        async def unreadable() -> list[Any]:
            raise HarnessError("the transcript is gone")

        agent.input_history = unreadable  # type: ignore[method-assign]  # its transcript is gone
        refused = await refusal(
            kernel, "kernel.sessions.switch", {"id": id, "harness": "other", "stopWork": True}
        )
        await settled()
        failed = await info(kernel, id)

    assert refused.data["reason"].startswith("Other did not start: what the earlier agent took")
    assert (failed["harness"], failed["state"], failed["switch"]["state"]) == (
        "fake",
        "interrupted",
        "failed",
    )
    assert id not in second.sessions


async def stopped_in_launch(kernel: Kernel, id: str) -> None:
    """Ask for a switch that the kernel stops in once the new agent is to be launched. Only
    this patch is undone: the test's own keep the stand-ins and environment of conftest."""
    reached = anyio.Event()

    async def forever(*_: object) -> None:
        reached.set()
        await anyio.sleep_forever()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Sessions, "launch", forever)
        kernel.sessions.tasks().start_soon(switch, kernel, id)
        with anyio.fail_after(5):
            await reached.wait()


def unfinished(key: str, state: Literal["ending", "starting"]) -> Switch:
    """A switch to the other harness, as a kernel that stopped in it at `state` kept it."""
    return Switch(
        id=key,
        harness="other",
        name="Other",
        previous="fake",
        previous_name="Fake",
        state=state,
        asked=now(),
    )


async def left_in(kernel: Kernel, id: str, switch: Switch) -> None:
    """Keep the session's record as a kernel stopped in `switch` would have left it."""
    record = kernel.sessions.record(id).model_copy(update={"switch": switch})
    await kernel.sessions.keep_records({**kernel.sessions.records, id: record})


def kept_record(data: Path, id: str) -> dict[str, Any]:
    """The session's record as kept, but for when it was last active."""
    sessions = json.loads((data / "sessions.json").read_text())["sessions"]
    record: dict[str, Any] = next(s for s in sessions if s["id"] == id)
    return {name: value for name, value in record.items() if name != "active"}


async def test_a_kernel_stopped_while_the_earlier_agent_ended_keeps_it(tmp_path: Path) -> None:
    first, second = harnesses()
    local, data = place(), tmp_path / "data"
    async with kernel_of(first, second, local, data) as kernel:
        id = await answered(kernel, first, "Hello")
        await left_in(kernel, id, unfinished("a1", "ending"))
    async with kernel_of(first, second, local, data) as kernel:
        await settled()
        after = await info(kernel, id)
        page = await chat(kernel, id)

    assert (after["harness"], after["state"]) == ("fake", "idle")
    assert "switch" not in after
    assert TOOK_OVER not in [event["text"] for event in page["events"]]


async def test_a_kernel_stopped_before_the_new_agent_started_puts_the_earlier_one_back(
    tmp_path: Path,
) -> None:
    first, second = harnesses()
    local, data = place(), tmp_path / "data"
    async with kernel_of(first, second, local, data) as kernel:
        id = await answered(kernel, first, "Hello")
        before = await info(kernel, id)
        await stopped_in_launch(kernel, id)
        switching = await info(kernel, id)
    async with kernel_of(first, second, local, data) as kernel:
        await settled()
        after = await info(kernel, id)
        await kernel.call("kernel.sessions.resume", {"id": id})
        await settled()
        resumed = await info(kernel, id)

    assert (switching["harness"], switching["state"]) == ("other", "starting")
    assert switching["switch"]["state"] == "starting"
    assert (after["harness"], after["state"]) == ("fake", "interrupted")
    assert after["conversation"] == before["conversation"]
    assert after["switch"]["reason"] == "Qoqpit stopped before Other started"
    assert (resumed["harness"], resumed["state"]) == ("fake", "idle")
    assert "switch" not in resumed


async def test_a_kernel_stopped_after_the_new_agent_started_finishes_the_switch_once(
    tmp_path: Path,
) -> None:
    first, second = harnesses()
    local, data = place(), tmp_path / "data"
    async with kernel_of(first, second, local, data) as kernel:
        id = await answered(kernel, first, "Hello")
        await switch(kernel, id)
        page = await chat(kernel, id)
        notice = next(e for e in page["events"] if e["text"] == TOOK_OVER)
        await left_in(kernel, id, unfinished(notice["id"].removeprefix(SWITCHED), "starting"))
    async with kernel_of(first, second, local, data) as kernel:
        await settled()
        after = await info(kernel, id)
        page = await chat(kernel, id)

    assert (after["harness"], after["state"]) == ("other", "idle")
    assert "switch" not in after
    assert [e["text"] for e in page["events"]].count(TOOK_OVER) == 1


async def test_a_restart_leaves_a_failed_switch_and_its_session_as_they_were(
    tmp_path: Path,
) -> None:
    first, refusing = FakeHarness(), Refusing("other", "Other")
    local, data = place(), tmp_path / "data"
    async with kernel_of(first, refusing, local, data) as kernel:
        id = await answered(kernel, first, "Hello")
        await refusal(kernel, "kernel.sessions.switch", {"id": id, "harness": "other"})
        await settled()
        failed = await info(kernel, id)
        kept = kept_record(data, id)
    async with kernel_of(first, refusing, local, data) as kernel:
        await settled()
        after = await info(kernel, id)

    assert kept_record(data, id) == kept
    assert (after["state"], after["switch"]) == (failed["state"], failed["switch"])

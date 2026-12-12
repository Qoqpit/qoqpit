"""Putting a session to sleep and waking it, on the fake harness and a clock the test moves:
a sleep waits for the agent's current work and can be withdrawn; sleeping ends the agent
and keeps the session; a wake, or the person's message, starts it again in its own
conversation; another session's message wakes a session that fell asleep by itself and is
held by one the person put to sleep; the idle rule and its exceptions; a session that
cannot be resumed; and a restart."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.chat_records import PERSON, ChatEvent
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Capabilities
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.session_records import now
from qoqpit.testing.fake_harness import Asks, FakeHarness, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat, usage
from tests.messages import answering, key, place, reached
from tests.sessions import create, refusal

pytestmark = pytest.mark.anyio

IDLE = "kernel.sessions.idleSleep"
STARTED_AGAIN = "The agent was started again in this conversation."
CANNOT = "This session cannot sleep because Fake cannot resume a conversation. It stays awake."


@asynccontextmanager
async def kernel_of(
    harness: FakeHarness, local: FakePlace, data: Path | None = None, minutes: int = 0
) -> AsyncIterator[Kernel]:
    """A kernel with the harness and the local place, putting sessions idle for `minutes`
    to sleep, or none."""
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", local)
    async with kernel.running():
        await kernel.call("kernel.settings.set", {"key": IDLE, "value": minutes})
        yield kernel


async def settled() -> None:
    await anyio.wait_all_tasks_blocked()


async def info(kernel: Kernel, id: str) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call("kernel.sessions.get", {"id": id})
    return found


async def until(kernel: Kernel, id: str, done: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
    """The session once `done` holds of it; a kept record is written in a thread."""
    with anyio.fail_after(5):
        while not done(found := await info(kernel, id)):  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.01)
    return found


async def sleep(kernel: Kernel, id: str) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call("kernel.sessions.sleep", {"id": id})
    await settled()
    return found


async def wake(kernel: Kernel, id: str) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call("kernel.sessions.wake", {"id": id})
    await settled()
    return found


async def idle_for(kernel: Kernel, minutes: int) -> None:
    """The kernel looks at the sessions with its clock `minutes` on, then goes back to now."""
    kernel.sleeps.clock = lambda: now() + timedelta(minutes=minutes)
    await kernel.sleeps.look()
    await settled()
    kernel.sleeps.clock = now


def notices(page: dict[str, Any]) -> list[str]:
    return [event["text"] for event in page["events"] if event["kind"] == "notice"]


def said(page: dict[str, Any]) -> list[tuple[str, str]]:
    found = [event for event in page["events"] if event["kind"] == "message"]
    return [(event["sender"]["kind"], event["text"]) for event in found]


async def test_a_sleep_waits_for_the_current_work_then_ends_the_agent_and_keeps_the_session() -> (
    None
):
    harness, local = FakeHarness(), place()
    async with kernel_of(harness, local) as kernel:
        id = (await create(kernel, place="local", name="Release notes"))["id"]
        agent = harness.session(id)
        agent.play(Takes("Write the notes."))
        pending = await sleep(kernel, id)
        working = await info(kernel, id)
        agent.play(Says("Written.", usage("r1")), Finishes())
        await settled()
        asleep = await info(kernel, id)
        page = await chat(kernel, id)
        listed = (await kernel.call("kernel.sessions.list"))["sessions"]

    assert (pending["state"], pending["sleep"]["state"], pending["sleep"]["by"]) == (
        "working",
        "pending",
        "person",
    )
    assert pending["sleep"].get("since") is None
    assert (working["state"], working["sleep"]["state"]) == ("working", "pending")
    assert (asleep["state"], asleep["sleep"]["state"], asleep["sleep"]["by"]) == (
        "sleeping",
        "sleeping",
        "person",
    )
    assert asleep["sleep"]["since"] is not None
    assert agent.ended
    assert asleep["conversation"] == pending["conversation"] is not None
    assert said(page) == [("person", "Write the notes."), ("agent", "Written.")]
    assert [session["id"] for session in listed] == [id]


async def test_a_pending_sleep_is_withdrawn_and_the_session_stays_awake() -> None:
    harness, local = FakeHarness(), place()
    async with kernel_of(harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        agent = harness.session(id)
        agent.play(Takes("Build it."))
        await sleep(kernel, id)
        withdrawn = await wake(kernel, id)
        agent.play(Finishes())
        await settled()
        awake = await info(kernel, id)

    assert withdrawn["state"] == "working"
    assert "sleep" not in withdrawn
    assert awake["state"] == "idle"
    assert "sleep" not in awake
    assert not agent.ended


async def test_wake_starts_the_agent_again_in_its_own_conversation() -> None:
    harness, local = answering(), place()
    async with kernel_of(harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        first = harness.session(id)
        asleep = await sleep(kernel, id)
        asleep = await info(kernel, id)
        again = await sleep(kernel, id)
        woken = await wake(kernel, id)
        second = harness.session(id)
        page = await chat(kernel, id)

    assert asleep["state"] == "sleeping"
    assert again["state"] == "sleeping"
    assert first.ended
    assert second is not first
    assert not second.ended
    assert woken["state"] == "idle"
    assert "sleep" not in woken
    assert woken["conversation"] == asleep["conversation"]
    assert "--resume" in harness.launches[id].command
    assert notices(page) == [STARTED_AGAIN]


async def test_a_message_the_person_sends_wakes_a_sleeping_session_and_is_given_once() -> None:
    harness, local = answering(), place()
    async with kernel_of(harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        await sleep(kernel, id)
        sent = await kernel.call("kernel.sessions.send", {"id": id, "text": "Carry on."})
        await settled()
        awake = await info(kernel, id)
        page = await chat(kernel, id)

    assert sent["delivery"] == "delivered"
    assert awake["state"] == "idle"
    assert harness.session(id).received == ["Carry on."]
    assert said(page) == [("person", "Carry on.")]


async def test_a_message_from_another_session_wakes_one_that_fell_asleep_by_itself() -> None:
    harness, local = answering(), place()
    async with kernel_of(harness, local, minutes=15) as kernel:
        sender = (await create(kernel, place="local", name="Planner"))["id"]
        id = (await create(kernel, place="local", name="Builder"))["id"]
        await kernel.call("kernel.sessions.draft", {"id": sender, "device": "d1", "draft": True})
        await idle_for(kernel, 16)
        asleep, awake_sender = await info(kernel, id), await info(kernel, sender)
        params = {"key": key(local, sender), "to": id, "text": "Build the release."}
        message = await kernel.call("kernel.messages.send", params)
        found = await reached(kernel, id)
        woken = await info(kernel, id)

    assert (asleep["state"], asleep["sleep"]["by"], asleep["sleep"]["idle"]) == (
        "sleeping",
        "idle",
        15,
    )
    assert awake_sender["state"] == "idle"
    assert "held" not in message
    assert [(m["state"], m["offers"]) for m in found] == [("delivered", 1)]
    assert woken["state"] == "idle"
    given = [text for text in harness.session(id).received if "Build the release." in text]
    assert len(given) == 1


async def test_a_session_the_person_put_to_sleep_holds_messages_until_it_is_woken() -> None:
    harness, local = answering(), place()
    async with kernel_of(harness, local) as kernel:
        sender = (await create(kernel, place="local", name="Planner"))["id"]
        id = (await create(kernel, place="local", name="Builder"))["id"]
        asleep_agent = harness.session(id)
        await sleep(kernel, id)
        params = {"key": key(local, sender), "to": id, "text": "Build the release."}
        message = await kernel.call("kernel.messages.send", params)
        await settled()
        held = await info(kernel, id)
        kept = (await kernel.call("kernel.messages.list", {"session": id}))["messages"]
        await wake(kernel, id)
        found = await reached(kernel, id)

    assert message["state"] == "queued"
    assert message["held"] == (
        "Builder was put to sleep by the person and holds the message until it is woken; it "
        "is given then"
    )
    assert held["state"] == "sleeping"
    assert asleep_agent.received == []
    assert [(m["state"], "held" in m) for m in kept] == [("queued", False)]
    assert [(m["state"], m["offers"]) for m in found] == [("delivered", 1)]
    given = [text for text in harness.session(id).received if "Build the release." in text]
    assert len(given) == 1


async def test_an_idle_session_falls_asleep_after_the_set_time_unless_something_keeps_it() -> None:
    harness, local = FakeHarness(), place()
    async with kernel_of(harness, local, minutes=15) as kernel:
        names = ("idle", "asking", "working", "draft", "wake")
        ids = {name: (await create(kernel, place="local", name=name))["id"] for name in names}
        harness.session(ids["asking"]).play(Takes("Which?"), Asks("A or B?", usage("r1")))
        harness.session(ids["asking"]).play(Finishes())
        harness.session(ids["working"]).play(Takes("Build it."))
        draft = {"id": ids["draft"], "device": "d1", "draft": True}
        await kernel.call("kernel.sessions.draft", draft)
        await until(kernel, ids["wake"], lambda found: found["conversation"] is not None)
        wake_set = {"key": key(local, ids["wake"]), "minutes": [0], "text": "Look."}
        await kernel.call("kernel.wakes.set", wake_set)
        await idle_for(kernel, 14)
        early = {name: (await info(kernel, id))["state"] for name, id in ids.items()}
        await idle_for(kernel, 16)
        await until(kernel, ids["idle"], lambda found: found["state"] == "sleeping")
        late = {name: (await info(kernel, id))["state"] for name, id in ids.items()}
        await kernel.call("kernel.sessions.draft", {**draft, "draft": False})
        await idle_for(kernel, 16)
        drafted = await until(kernel, ids["draft"], lambda found: found["state"] == "sleeping")

    assert set(early.values()) == {"idle", "waiting", "working"}
    assert late == {
        "idle": "sleeping",
        "asking": "waiting",
        "working": "working",
        "draft": "idle",
        "wake": "idle",
    }
    assert drafted["sleep"]["by"] == "idle"


async def test_idle_sleep_is_off_when_the_setting_says_off() -> None:
    harness, local = answering(), place()
    async with kernel_of(harness, local, minutes=0) as kernel:
        id = (await create(kernel, place="local"))["id"]
        await idle_for(kernel, 24 * 60)
        awake = await info(kernel, id)
        setting = await kernel.call("kernel.settings.get", {"key": IDLE})

    assert awake["state"] == "idle"
    assert (setting["default"], setting["choices"]) == (60, [0, 15, 30, 60, 120])


async def test_a_session_that_cannot_be_resumed_is_not_put_to_sleep_with_the_reason() -> None:
    cannot = Capabilities(terminal=False, resume=False, reports_state=True)
    harness, local = FakeHarness(capabilities=cannot), place()
    async with kernel_of(harness, local, minutes=15) as kernel:
        id = (await create(kernel, place="local"))["id"]
        refused = await refusal(kernel, "kernel.sessions.sleep", {"id": id})
        await refusal(kernel, "kernel.sessions.sleep", {"id": id})
        await idle_for(kernel, 16)
        awake = await info(kernel, id)
        page = await chat(kernel, id)

    assert refused.code == REFUSED
    assert refused.data == {"reason": CANNOT, "id": id}
    assert awake["state"] == "idle"
    assert "sleep" not in awake
    assert not harness.session(id).ended
    assert notices(page) == [CANNOT]


async def test_sleep_is_kept_over_a_restart_and_a_sleeping_session_is_not_resumed_by_itself(
    tmp_path: Path,
) -> None:
    harness, local, data = FakeHarness(), place(), tmp_path / "data"
    async with kernel_of(harness, local, data) as kernel:
        id = (await create(kernel, place="local"))["id"]
        harness.session(id).play(Takes("Build it."))
        await kernel.call("kernel.sessions.sleep", {"id": id})
        await until(kernel, id, lambda found: "sleep" in found)

    async with kernel_of(harness, local, data) as kernel:
        pending = await until(kernel, id, lambda found: found["state"] == "working")
        harness.session(id).play(Finishes())
        asleep = await until(kernel, id, lambda found: found["state"] == "sleeping")
    launches = dict(harness.launches)

    async with kernel_of(harness, local, data) as kernel:
        await settled()
        restarted = await info(kernel, id)
        after = dict(harness.launches)
        still_ended = harness.session(id).ended
        woken = await kernel.call("kernel.sessions.wake", {"id": id})

    assert pending["sleep"]["state"] == "pending"
    assert asleep["sleep"]["state"] == "sleeping"
    assert restarted["state"] == "sleeping"
    assert after == launches
    assert still_ended
    assert woken["state"] == "idle"
    assert not harness.session(id).ended


async def test_an_agents_wake_never_wakes_a_session_put_to_sleep() -> None:
    harness, local = answering(), place()
    async with kernel_of(harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        start = datetime.now().astimezone().replace(minute=5, second=0, microsecond=0)
        kernel.wakes.clock = lambda: start
        wake_set = {"key": key(local, id), "minutes": [10], "text": "Look."}
        await kernel.call("kernel.wakes.set", wake_set)
        await sleep(kernel, id)
        launches = dict(harness.launches)
        kernel.wakes.clock = lambda: start.replace(minute=10)
        await kernel.wakes.give_due()
        await settled()
        asleep = await info(kernel, id)

    assert asleep["state"] == "sleeping"
    assert dict(harness.launches) == launches
    assert harness.session(id).received == []


async def test_an_unused_session_sleeps_past_an_uncertain_command_and_wakes_fresh() -> None:
    harness, local = answering(), place()
    async with kernel_of(harness, local, minutes=15) as kernel:
        id = (await create(kernel, place="local"))["id"]
        harness.session(id).conversation_id = None
        await kernel.sessions.update(id, conversation=None)
        opened = await kernel.sessions.chats.open(id)
        command = ChatEvent(
            id="sent-usage",
            kind="message",
            at=now(),
            sender=PERSON,
            text="/usage",
            waiting=True,
            uncertain=True,
        )
        opened.kept = opened.kept.model_copy(update={"waiting": [command]})
        await idle_for(kernel, 16)
        asleep = await info(kernel, id)
        # The fake follows its ended session again for an equal launch; a fresh start is not.
        del harness.launches[id]
        woken = await wake(kernel, id)

    assert (asleep["state"], asleep.get("resumeRefused")) == ("sleeping", None)
    assert woken["state"] == "idle"
    assert "--resume" not in harness.launches[id].command


async def test_a_sleeping_session_is_told_of_before_it_is_recovered() -> None:
    harness, local = answering(), place()
    async with kernel_of(harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        await sleep(kernel, id)
        # As after a restart, while another session opens and asks of this one.
        kernel.sessions.stopped.discard(id)
        found = await info(kernel, id)

    assert (found["state"], found.get("resumeRefused")) == ("sleeping", None)

"""The wake a session's agent sets for itself, on the fake harness and a clock the test
moves: given at its minutes while the conversation that set it is idle, as the kernel's
words, once; skipped while the agent works or does not run; held while one still waits;
kept over a restart; dropped by a new conversation; and turned off by the person."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.wake_records import Wake, due
from qoqpit.testing.fake_harness import Ends, FakeHarness, Finishes, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat
from tests.messages import answering, key, place
from tests.sessions import create, refusal

pytestmark = pytest.mark.anyio

START = datetime(2026, 12, 8, 10, 5, tzinfo=UTC)
WOKEN = "[Your wake, set by this session for"


class Clock:
    """The kernel's clock, which only the test moves; the kernel's wait for the next
    minute lasts until the test has moved the clock past it."""

    def __init__(self, at: datetime = START) -> None:
        self.at = at
        self._moved = anyio.Event()

    def __call__(self) -> datetime:
        return self.at

    async def sleep(self, seconds: float) -> None:
        until = self.at + timedelta(seconds=seconds)
        while self.at < until:
            await self._moved.wait()

    async def move(self, hour: int, minute: int, second: int = 0) -> None:
        self.at = START.replace(hour=hour, minute=minute, second=second)
        moved, self._moved = self._moved, anyio.Event()
        moved.set()
        await anyio.wait_all_tasks_blocked()


@asynccontextmanager
async def woken(
    data: Path | None, harness: FakeHarness, local: FakePlace, clock: Clock
) -> AsyncIterator[Kernel]:
    """A kernel on the test's clock, with its harness and the local place."""
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", local)
    kernel.wakes.clock, kernel.wakes.sleep = clock, clock.sleep
    async with kernel.running():
        yield kernel


async def wake(kernel: Kernel, method: str, **params: Any) -> dict[str, Any]:
    result: dict[str, Any] = await kernel.call(f"kernel.wakes.{method}", params)
    await anyio.wait_all_tasks_blocked()
    return result


def woke(harness: FakeHarness, session: str) -> list[str]:
    """What the session's agent was given by its wake."""
    return [text for text in harness.session(session).received if text.startswith(WOKEN)]


async def given(harness: FakeHarness, session: str, count: int) -> list[str]:
    """The wakes given, once there are `count`; the kernel keeps records in threads."""
    with anyio.fail_after(5):
        while True:
            if len(found := woke(harness, session)) >= count:
                await anyio.wait_all_tasks_blocked()
                return found
            await anyio.sleep(0.01)


def sender(event: dict[str, Any]) -> tuple[str, bool]:
    return event["sender"]["kind"], event["sender"].get("wake", False)


async def shown(kernel: Kernel, session: str) -> Any:
    info = await kernel.call("kernel.sessions.get", {"id": session})
    return info.get("wake")


async def test_the_wake_is_given_at_each_of_its_minutes_once_as_the_kernels_words() -> None:
    harness, local, clock = answering(), place(), Clock()
    async with woken(None, harness, local, clock) as kernel:
        id = (await create(kernel, place="local"))["id"]
        text = "Look at the build."
        setting = await wake(kernel, "set", key=key(local, id), minutes=[40, 10, 10], text=text)
        await clock.move(10, 9, 59)
        before = woke(harness, id)
        await clock.move(10, 10)
        first = woke(harness, id)
        await clock.move(10, 10, 30)
        again = woke(harness, id)
        await clock.move(10, 40)
        page = await chat(kernel, id)
        info = await shown(kernel, id)

    assert setting["session"] == id
    assert (setting["wake"]["minutes"], setting["wake"]["text"]) == ([10, 40], text)
    assert before == []
    assert len(first) == 1
    assert again == first
    head, body = first[0].split("\n", 1)
    assert head == (
        "[Your wake, set by this session for :10, :40 of each hour; not a message from the "
        'person. Turn it off with "$QOQPIT_MESSAGES/qoqpit-message" wake off]'
    )
    assert body == text
    assert len(woke(harness, id)) == 2
    events = [event for event in page["events"] if event["kind"] == "message"]
    assert [sender(event) for event in events] == [("kernel", True)] * 2
    assert (info["minutes"], info["text"]) == ([10, 40], text)
    assert info["last"].startswith("2026-12-08T10:40:00")


async def test_a_minute_through_which_the_agent_works_is_skipped() -> None:
    harness, local, clock = answering(), place(), Clock()
    async with woken(None, harness, local, clock) as kernel:
        id = (await create(kernel, place="local"))["id"]
        agent = harness.session(id)
        await wake(kernel, "set", key=key(local, id), minutes=[10, 40], text="Check.")
        agent.play(Takes("Build it."))
        await clock.move(10, 10)
        await clock.move(10, 11)
        agent.play(Finishes())
        await anyio.wait_all_tasks_blocked()
        skipped = woke(harness, id)
        agent.play(Takes("Test it."))
        await clock.move(10, 40)
        working = woke(harness, id)
        await clock.move(10, 40, 30)
        agent.play(Finishes())
        late = await given(harness, id, 1)

    assert skipped == working == []
    assert len(late) == 1


async def test_at_most_one_wake_waits_for_the_agent() -> None:
    harness, local, clock = FakeHarness(), place(), Clock()
    async with woken(None, harness, local, clock) as kernel:
        id = (await create(kernel, place="local"))["id"]
        agent = harness.session(id)
        await wake(kernel, "set", key=key(local, id), minutes=[10, 20], text="Check.")
        await clock.move(10, 10)
        (first,) = woke(harness, id)
        waiting = (await chat(kernel, id))["waiting"]
        await clock.move(10, 20)
        held = woke(harness, id)
        agent.play(Takes(first), Finishes())
        await clock.move(11, 10)
        after = woke(harness, id)

    assert [sender(event) for event in waiting] == [("kernel", True)]
    assert held == [first]
    assert after == [first, first]


async def test_a_wake_outlasts_a_restart_and_is_not_given_twice_at_one_minute(
    tmp_path: Path,
) -> None:
    harness, local, clock = answering(), place(), Clock()
    async with woken(tmp_path, harness, local, clock) as kernel:
        id = (await create(kernel, place="local"))["id"]
        await wake(kernel, "set", key=key(local, id), minutes=[10, 40], text="Check.")
        await clock.move(10, 10)
        await given(harness, id, 1)

    clock = Clock(START.replace(minute=10, second=30))
    async with woken(tmp_path, harness, local, clock) as kernel:
        kept = await wake(kernel, "get", session=id)
        info = await shown(kernel, id)
        await clock.move(10, 40)
        await given(harness, id, 2)

    assert kept["wake"]["minutes"] == info["minutes"] == [10, 40]
    assert len(woke(harness, id)) == 2


async def test_a_new_conversation_in_the_session_starts_without_the_wake() -> None:
    harness, local, clock = answering(), place(), Clock()
    async with woken(None, harness, local, clock) as kernel:
        id = (await create(kernel, place="local"))["id"]
        agent = harness.session(id)
        await wake(kernel, "set", key=key(local, id), minutes=[10], text="Check.")
        agent.conversation_id = "conversation-new"
        agent.play(Takes("/clear"), Finishes())
        await anyio.wait_all_tasks_blocked()
        info = await shown(kernel, id)
        await clock.move(10, 10)
        kept = await wake(kernel, "get", key=key(local, id))
        record = kernel.sessions.record(id)

    assert info is None
    assert woke(harness, id) == []
    assert kept == {"session": id, "wake": None}
    assert record.wake is None


async def test_the_person_turns_the_wake_off() -> None:
    harness, local, clock = answering(), place(), Clock()
    async with woken(None, harness, local, clock) as kernel:
        id = (await create(kernel, place="local"))["id"]
        await wake(kernel, "set", key=key(local, id), minutes=[10], text="Check.")
        off = await wake(kernel, "off", session=id)
        info = await shown(kernel, id)
        await clock.move(10, 10)

    assert off == {"session": id, "wake": None}
    assert info is None
    assert woke(harness, id) == []


async def test_a_session_whose_agent_does_not_run_is_not_woken_and_keeps_nothing() -> None:
    harness, local, clock = answering(), place(), Clock()
    async with woken(None, harness, local, clock) as kernel:
        id = (await create(kernel, place="local"))["id"]
        await wake(kernel, "set", key=key(local, id), minutes=[10], text="Check.")
        harness.session(id).play(Ends())
        await anyio.wait_all_tasks_blocked()
        await clock.move(10, 10)
        page = await chat(kernel, id)
        info = await kernel.call("kernel.sessions.get", {"id": id})

    assert woke(harness, id) == []
    assert page["waiting"] == []
    assert info["state"] == "interrupted"
    assert info["wake"]["minutes"] == [10]


async def test_a_wake_is_refused_without_a_key_of_the_kernel_or_a_known_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, local, clock = answering(), place(), Clock()
    async with woken(None, harness, local, clock) as kernel:
        id = (await create(kernel, place="local"))["id"]
        stranger = await refusal(
            kernel, "kernel.wakes.set", {"key": "nobody", "minutes": [1], "text": "Hi."}
        )
        both = await refusal(kernel, "kernel.wakes.off", {"key": key(local, id), "session": id})
        neither = await refusal(kernel, "kernel.wakes.get", {})
        invalid = [
            await refusal(kernel, "kernel.wakes.set", {"key": key(local, id), **params})
            for params in (
                {"minutes": [60], "text": "Hi."},
                {"minutes": [], "text": "Hi."},
                {"minutes": [1], "text": "  "},
            )
        ]
        monkeypatch.setattr(harness.session(id), "conversation_id", None)
        unknown = await refusal(
            kernel, "kernel.wakes.set", {"key": key(local, id), "minutes": [1], "text": "Hi."}
        )

    assert stranger.code == both.code == neither.code == unknown.code == REFUSED
    assert stranger.data["reason"] == "the message key names no session"
    assert [error.code for error in invalid] == [INVALID_PARAMS] * 3
    assert unknown.data["reason"] == "the session's conversation is not known yet"


def test_a_minute_is_due_while_it_lasts_after_the_wake_was_set_and_until_it_is_given() -> None:
    wake = Wake(minutes=[0, 30], text="Check.", since=START, conversation="c")
    at = START.replace(minute=30)

    assert due(wake, START.replace(minute=29, second=59)) is None
    assert due(wake, at) == due(wake, at.replace(second=59)) == at
    assert due(wake, at.replace(minute=31)) is None
    assert due(wake, START.replace(hour=11, minute=0, second=1)) == START.replace(hour=11, minute=0)
    assert due(wake.model_copy(update={"last": at}), at.replace(second=10)) is None
    assert due(wake.model_copy(update={"since": at}), at.replace(second=10)) is None

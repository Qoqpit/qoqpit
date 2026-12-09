"""What the sessions that hold a note are told of it, on the fake harness and a clock the
test moves: every other holder once, naming the note, its writer and the new version, as
the kernel's words, and never the writer; quick changes told once in `TELL_EVERY` with the
newest version; a sleeping holder told once it wakes, and not woken for it; attaching and
detaching told to that session once; and a restart between a change and its notice."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.note_notices import OWED, TELL_EVERY
from qoqpit.kernel.places import PLACES
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.chats import chat
from tests.messages import answering, key, place
from tests.sessions import create
from tests.test_session_sleep import info, sleep, wake
from tests.test_wakes import START, Clock

pytestmark = pytest.mark.anyio

PLAN = "<h1>Plan</h1><p>Read the code.</p>"
SHOW = 'Show it with "$QOQPIT_MESSAGES/qoqpit-note" show plan before you write it'


def changed(by: str, version: int) -> str:
    return f'[{by} changed the note "Plan" (plan); it is at version {version}. {SHOW} again.]'


ATTACHED = f'[The person attached the note "Plan" (plan) to this session. {SHOW}.]'
DETACHED = (
    '[The person detached the note "Plan" (plan) from this session, which no longer holds it.]'
)


@asynccontextmanager
async def kernel_of(
    data: Path | None, harness: FakeHarness, local: FakePlace, clock: Clock
) -> AsyncIterator[Kernel]:
    """A kernel with the harness and the local place, its notices on the test's clock."""
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", local)
    kernel.notes.notices.clock, kernel.notes.notices.sleep = clock, clock.sleep
    async with kernel.running():
        await kernel.call("kernel.settings.set", {"key": "kernel.sessions.idleSleep", "value": 0})
        yield kernel


async def notes(kernel: Kernel, method: str, **params: Any) -> Any:
    found = await kernel.call(f"kernel.notes.{method}", params)
    await anyio.wait_all_tasks_blocked()
    return found


def told(harness: FakeHarness, session: str) -> list[str]:
    """What the session's agent was told about the note."""
    agent = harness.session(session)
    return [text for text in agent.received if '"Plan" (plan)' in text]


async def given(harness: FakeHarness, session: str, count: int) -> list[str]:
    """What the session's agent was told, once it was told `count` times."""
    with anyio.fail_after(5):
        while len(found := told(harness, session)) < count:  # noqa: ASYNC110 - the fake is polled
            await anyio.sleep(0.01)
    await anyio.wait_all_tasks_blocked()
    return found


async def two_holders(kernel: Kernel, local: FakePlace) -> tuple[str, str]:
    """Planner, whose agent creates the note, and Worker, which the person attaches it to;
    Worker's agent is told of the attaching."""
    planner = (await create(kernel, place="local", name="Planner"))["id"]
    worker = (await create(kernel, place="local", name="Worker"))["id"]
    await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
    await notes(kernel, "attach", id="plan", session=worker)
    return planner, worker


async def write(kernel: Kernel, local: FakePlace, session: str, base: int) -> None:
    content = f"<p>Version {base + 1}.</p>"
    await notes(kernel, "write", key=key(local, session), id="plan", content=content, base=base)


async def test_every_other_holder_is_told_once_and_the_writer_is_not(tmp_path: Path) -> None:
    harness, local, clock = answering(), place(), Clock()
    async with kernel_of(tmp_path, harness, local, clock) as kernel:
        planner, worker = await two_holders(kernel, local)
        reviewer = (await create(kernel, place="local", name="Reviewer"))["id"]
        ended = (await create(kernel, place="local", name="Ended"))["id"]
        other = (await create(kernel, place="local", name="Other"))["id"]
        for holder in (reviewer, ended):
            await notes(kernel, "attach", id="plan", session=holder)
        await kernel.call("kernel.sessions.end", {"id": ended})

        await write(kernel, local, planner, 1)

        notice = changed('Session "Planner"', 2)
        assert await given(harness, worker, 2) == [ATTACHED, notice]
        assert await given(harness, reviewer, 2) == [ATTACHED, notice]
        assert told(harness, planner) == told(harness, other) == []
        page = await chat(kernel, worker)
        (shown,) = [event for event in page["events"] if event["text"] == notice]
        assert (shown["sender"]["kind"], shown["kind"]) == ("kernel", "message")
        assert (await chat(kernel, ended))["waiting"] == []
        assert not (tmp_path / OWED).exists()


async def test_quick_changes_make_one_notice_with_the_newest_version(tmp_path: Path) -> None:
    harness, local, clock = answering(), place(), Clock()
    async with kernel_of(tmp_path, harness, local, clock) as kernel:
        planner, worker = await two_holders(kernel, local)
        await clock.move(10, 6)
        await write(kernel, local, planner, 1)
        assert await given(harness, worker, 2) == [ATTACHED, changed('Session "Planner"', 2)]

        await write(kernel, local, planner, 2)
        await write(kernel, local, planner, 3)
        await notes(kernel, "write", id="plan", content="<p>Mine.</p>", base=4, person=True)
        await clock.move(10, 6, int(TELL_EVERY) - 1)

        assert len(told(harness, worker)) == 2
        assert (tmp_path / OWED).exists()
        assert await given(harness, planner, 1) == [changed("The person", 5)]

        await clock.move(10, 7)

        assert await given(harness, worker, 3) == [
            ATTACHED,
            changed('Session "Planner"', 2),
            changed("The person", 5),
        ]
        await clock.move(10, 9)
        assert len(told(harness, worker)) == 3
        assert not (tmp_path / OWED).exists()


async def test_a_sleeping_holder_is_told_once_when_it_wakes_and_is_not_woken(
    tmp_path: Path,
) -> None:
    harness, local, clock = answering(), place(), Clock()
    async with kernel_of(tmp_path, harness, local, clock) as kernel:
        planner, worker = await two_holders(kernel, local)
        await given(harness, worker, 1)
        await sleep(kernel, worker)
        asleep = harness.session(worker)

        for base in (1, 2, 3):
            await write(kernel, local, planner, base)
            await clock.move(10, 5 + base)

        assert (await info(kernel, worker))["state"] == "sleeping"
        waiting = (await chat(kernel, worker))["waiting"]
        assert [(e["id"], e["sender"]["kind"]) for e in waiting] == [("note-plan.4", "kernel")]
        assert told(harness, worker) == [ATTACHED]
        assert asleep.received == [ATTACHED]

        await wake(kernel, worker)

        assert await given(harness, worker, 1) == [changed('Session "Planner"', 4)]
        await clock.move(10, 20)
        assert told(harness, worker) == [changed('Session "Planner"', 4)]
        assert (await chat(kernel, worker))["waiting"] == []


async def test_attaching_and_detaching_tell_that_sessions_agent_once(tmp_path: Path) -> None:
    harness, local, clock = answering(), place(), Clock()
    async with kernel_of(tmp_path, harness, local, clock) as kernel:
        planner, worker = await two_holders(kernel, local)
        await notes(kernel, "attach", id="plan", session=worker)
        assert await given(harness, worker, 1) == [ATTACHED]

        await notes(kernel, "detach", id="plan", session=worker)

        assert await given(harness, worker, 2) == [ATTACHED, DETACHED]
        assert told(harness, planner) == []
        await write(kernel, local, planner, 1)
        assert told(harness, worker) == [ATTACHED, DETACHED]

        await sleep(kernel, worker)
        await notes(kernel, "attach", id="plan", session=worker)
        await notes(kernel, "detach", id="plan", session=worker)
        assert (await chat(kernel, worker))["waiting"] == []


async def test_a_restart_between_a_change_and_its_notice_loses_and_repeats_nothing(
    tmp_path: Path,
) -> None:
    harness, local = answering(), place()
    async with kernel_of(tmp_path, harness, local, Clock()) as kernel:
        planner, worker = await two_holders(kernel, local)
        await write(kernel, local, planner, 1)
        await given(harness, worker, 2)
        await write(kernel, local, planner, 2)
        assert len(told(harness, worker)) == 2
        await sleep(kernel, planner)
        await notes(kernel, "write", id="plan", content="<p>Mine.</p>", base=3, person=True)
    assert (tmp_path / OWED).exists()

    clock = Clock(START.replace(second=int(TELL_EVERY) - 1))
    async with kernel_of(tmp_path, harness, local, clock) as kernel:
        assert len(told(harness, worker)) == 2
        await clock.move(10, 7)
        assert await given(harness, worker, 3) == [
            ATTACHED,
            changed('Session "Planner"', 2),
            changed("The person", 4),
        ]
        await wake(kernel, planner)
        assert await given(harness, planner, 1) == [changed("The person", 4)]
        await clock.move(10, 30)

    assert len(told(harness, worker)) == 3
    assert len(told(harness, planner)) == 1
    assert not (tmp_path / OWED).exists()

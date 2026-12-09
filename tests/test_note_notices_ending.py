"""A note written just as a holding agent finishes, on stand-ins whose end the kernel takes
in only when the test lets it go: the agent has ended, or is being ended to sleep after its
turn, while the kernel still has it. The notice waits, held, for the agent's next run, is
kept over a restart of the kernel, and is given once, whether or not the kernel types to
the agent."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import ClassVar

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import ConversationEvent
from qoqpit.kernel.notes import edited
from qoqpit.testing import fake_harness
from qoqpit.testing.fake_harness import Ends, FakeSession, Finishes, Takes
from tests.messages import answering, key, place
from tests.sessions import create, running
from tests.test_note_person import PLAN, chat_when, given, interrupted, notes, told
from tests.test_session_sleep import until

pytestmark = pytest.mark.anyio

NOTICE = "note-plan.2"


class Lingers(FakeSession):
    """A stand-in whose end the kernel takes in only once the test lets it go: its
    conversation is still followed after its agent ended, and its end returns only then."""

    let_go: ClassVar[anyio.Event]

    def events(self, after: str | None = None) -> AsyncIterator[ConversationEvent]:
        return self._lingering(super().events(after))

    def events_with_input(self) -> AsyncIterator[ConversationEvent]:
        return self._lingering(super().events_with_input())

    async def _lingering(
        self, events: AsyncIterator[ConversationEvent]
    ) -> AsyncIterator[ConversationEvent]:
        async for event in events:
            yield event
        await self.let_go.wait()

    async def end(self) -> None:
        await super().end()
        await self.let_go.wait()


class LingersUntyped(Lingers):
    """The same for an agent the kernel does not type to: it is given each message."""

    try_input = None  # type: ignore[assignment]  # no terminal input, so no TerminalInputSession
    input_history = None  # type: ignore[assignment]  # no terminal input, so no TerminalInputSession


AGENTS = pytest.mark.parametrize("agent", [Lingers, LingersUntyped], ids=["typed", "untyped"])


def lingering(monkeypatch: pytest.MonkeyPatch, agent: type[Lingers]) -> anyio.Event:
    """The harness's sessions are `agent`s, and the event that lets their end go."""
    let_go = anyio.Event()
    monkeypatch.setattr(fake_harness, "FakeSession", agent)
    monkeypatch.setattr(Lingers, "let_go", let_go, raising=False)
    return let_go


async def held(kernel: Kernel, session: str) -> list[str]:
    """The session's waiting messages held for its agent's next run, once the notice is
    among them; the kernel keeps them in a thread."""
    chat = await kernel.sessions.chats.open(session)
    with anyio.fail_after(5):
        while chat.kept.input_phase.get(NOTICE) != "held":  # noqa: ASYNC110 - the kernel is polled
            await anyio.sleep(0.01)
    return [row.id for row in chat.kept.waiting if chat.kept.input_phase.get(row.id) == "held"]


async def given_once(kernel: Kernel, session: str, notice: str) -> None:
    """The conversation shows the notice once, as taken, with nothing left waiting."""
    chat = await chat_when(
        kernel,
        session,
        lambda c: not c["waiting"] and any(e["text"] == notice for e in c["events"]),
    )
    assert [e["text"] for e in chat["events"]].count(notice) == 1


@AGENTS
async def test_a_notice_given_as_the_agent_ends_waits_for_its_next_run_over_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: type[Lingers]
) -> None:
    let_go, harness, local = lingering(monkeypatch, agent), answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        harness.session(planner).play(Ends())

        await notes(kernel, "write", id="plan", content="<p>1</p>", base=1, person=True)

        assert await held(kernel, planner) == [NOTICE]
        let_go.set()
        await interrupted(kernel, planner)
        assert await held(kernel, planner) == [NOTICE]
        assert told(harness, planner) == []
        notice = edited(await kernel.notes.read("plan", 2))

    async with running(tmp_path, harness, local) as kernel:
        assert await held(kernel, planner) == [NOTICE]
        assert told(harness, planner) == []
        await kernel.call("kernel.sessions.resume", {"id": planner})
        assert await given(harness, planner, 1) == [notice]
        await given_once(kernel, planner, notice)

    async with running(tmp_path, harness, local) as kernel:
        await until(kernel, planner, lambda found: found["state"] == "idle")
        await anyio.sleep(0.2)
        assert told(harness, planner) == [notice]
        await given_once(kernel, planner, notice)


@AGENTS
async def test_a_notice_given_as_the_agent_falls_asleep_after_its_turn_is_given_once_awake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: type[Lingers]
) -> None:
    let_go, harness, local = lingering(monkeypatch, agent), answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        asleep = harness.session(planner)
        asleep.play(Takes("Work."))
        await kernel.call("kernel.sessions.sleep", {"id": planner})
        asleep.play(Finishes())
        with anyio.fail_after(5):
            while not asleep.ended:  # noqa: ASYNC110 - the stand-in is polled
                await anyio.sleep(0.01)

        await notes(kernel, "write", id="plan", content="<p>1</p>", base=1, person=True)

        assert await held(kernel, planner) == [NOTICE]
        let_go.set()
        await until(kernel, planner, lambda found: found["state"] == "sleeping")
        assert await held(kernel, planner) == [NOTICE]
        assert asleep.received == []

        await kernel.call("kernel.sessions.wake", {"id": planner})
        notice = edited(await kernel.notes.read("plan", 2))
        assert await given(harness, planner, 1) == [notice]
        await given_once(kernel, planner, notice)
        await anyio.sleep(0.2)
        assert told(harness, planner) == [notice]

"""The contract tests every harness passes.

A harness runs the suite by naming itself and a driver, which plays the suite's steps
(`qoqpit.testing.fake_harness`) in the harness's own source: its files and reports in
the place, or its protocol. The fake harness's driver plays them on the fake itself; a
real harness's driver writes what the real program would write.

    class TestMyHarness(HarnessContract):
        @pytest.fixture
        def harness(self) -> Harness:
            return MyHarness()

        @pytest.fixture
        def drive(self, harness: Harness, place: Place) -> Drive:
            return lambda running: MyDriver(place, running)

The place is a `FakePlace` unless the subclass names another. The suite knows only the
harness and place contracts and the public API; it starts a terminal only for a
harness that declares one.
"""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from itertools import pairwise
from typing import Protocol

import anyio
import pytest

from qoqpit.kernel.agent_kinds import ID
from qoqpit.kernel.harnesses import (
    ConversationEvent,
    Harness,
    HarnessSession,
    LaunchRequest,
    Running,
    SessionEndedError,
    SourceLaunch,
    Usage,
)
from qoqpit.kernel.places import Place, TerminalSpec
from qoqpit.testing.fake_harness import (
    Asks,
    AsksPermission,
    Calls,
    Ends,
    Finishes,
    Interrupted,
    Returns,
    Says,
    Step,
    Takes,
)
from qoqpit.testing.harness_events import offer, take, to_the_end, until, until_text
from qoqpit.testing.harness_login import HarnessLoginContract
from qoqpit.testing.harness_models import HarnessModelsContract
from qoqpit.testing.harness_questions import HarnessQuestionsContract
from qoqpit.testing.places import FakePlace

__all__ = ["Drive", "HarnessContract", "take", "to_the_end", "until", "until_text"]

FIX = "Fix the failing test, please."
ALSO = "Also run the linter."
AGAIN = "Check it again:\n- the test\n- the linter"
MODEL = "contract-model"


class Driver(Protocol):
    """Plays steps in a harness's source, and tells what the harness gave its agent."""

    async def play(self, *steps: Step) -> None: ...

    async def instructions(self) -> str: ...

    async def received(self) -> list[str]:
        """The messages the agent was given, in order."""
        ...

    async def stops(self) -> int:
        """The times the agent was told to stop its turn."""
        ...


Drive = Callable[[Running], Driver]
"""Makes the driver of a session that was launched and opened."""


def usage(reply: str, output: int = 5) -> Usage:
    return Usage(reply, MODEL, fresh_input=10, cache_write=20, cache_read=30, output=output)


def told(events: list[ConversationEvent]) -> list[tuple[str, str]]:
    return [(event.kind, event.text) for event in events]


class HarnessContract(HarnessLoginContract, HarnessModelsContract, HarnessQuestionsContract):
    @pytest.fixture
    def harness(self) -> Harness:
        raise NotImplementedError("a subclass names the implementation in this fixture")

    @pytest.fixture
    def place(self) -> Place:
        return FakePlace()

    @pytest.fixture
    def drive(self, harness: Harness, place: Place) -> Drive:
        raise NotImplementedError("a subclass names its driver in this fixture")

    @pytest.fixture
    def records_effort(self) -> bool:
        """Whether the harness's own record names each reply's reasoning effort; a harness
        whose record names none reports none, never a default."""
        return True

    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"

    @asynccontextmanager
    async def started(
        self, harness: Harness, place: Place, drive: Drive, request: LaunchRequest | None = None
    ) -> AsyncIterator[tuple[HarnessSession, Driver]]:
        """Launch a session as the kernel will, open it and make its driver."""
        running = await self.launched(harness, place, request)
        async with harness.open(running, place) as session:
            yield session, drive(running)

    async def launched(
        self, harness: Harness, place: Place, request: LaunchRequest | None = None
    ) -> Running:
        request = request or LaunchRequest("contract", "/work/contract")
        launch = await harness.launch(request, place)
        assert launch.command
        assert launch.folder == request.folder
        spec = launch.terminal(request.session)
        assert isinstance(spec, TerminalSpec)
        terminal = await place.start(spec) if harness.capabilities.terminal else None
        return Running(request.session, launch, terminal.name if terminal else None)

    def test_follows_the_protocol(self, harness: Harness) -> None:
        assert isinstance(harness, Harness)

    def test_its_id_and_name(self, harness: Harness) -> None:
        assert ID.fullmatch(harness.id)
        assert harness.name.strip()
        assert "\n" not in harness.name

    def test_its_models_have_distinct_ids_and_one_line_names(self, harness: Harness) -> None:
        models = harness.capabilities.models

        assert len({model.id for model in models}) == len(models)
        assert all(model.name.strip() and "\n" not in model.name for model in models)

    @pytest.mark.anyio
    @pytest.mark.parametrize("kind", ["Be brief.\n\n", ""])
    async def test_a_launch_passes_kind_and_kernel_instructions_to_the_agent(
        self, harness: Harness, place: Place, drive: Drive, kind: str
    ) -> None:
        text = (
            f'{kind}Use `"$QOQPIT_MESSAGES/qoqpit-note"` to keep notes.\n\n'
            "You can write first to another session. "
            'Run `"$QOQPIT_MESSAGES/qoqpit-message" peers` to list sessions '
            'and `"$QOQPIT_MESSAGES/qoqpit-message" send` to write. '
            'Run `"$QOQPIT_MESSAGES/qoqpit-message" --help` for details.'
        )
        folder = await place.prepare("kind", {"instructions.md": text.encode()}) if kind else None
        request = LaunchRequest("s1", "/work/s1", instructions=text, kind_folder=folder)
        async with self.started(harness, place, drive, request) as (_, driver):
            assert text in await driver.instructions()

    @pytest.mark.anyio
    async def test_a_launch_takes_each_model_it_offers(
        self, harness: Harness, place: Place
    ) -> None:
        for model in harness.capabilities.models:
            assert (await harness.launch(LaunchRequest("s1", "/work", model.id), place)).command

    @pytest.mark.anyio
    async def test_a_launch_refuses_a_model_it_does_not_offer(
        self, harness: Harness, place: Place
    ) -> None:
        if harness.capabilities.model_reader is not None:
            pytest.skip("the kernel checks a model against the models it read")
        with pytest.raises(ValueError, match="no-such-model"):
            await harness.launch(LaunchRequest("s1", "/work", "no-such-model"), place)

    @pytest.mark.anyio
    async def test_a_launch_carries_what_its_model_source_needs(
        self, harness: Harness, place: Place
    ) -> None:
        source = SourceLaunch(
            environment={"CONTRACT_ADDRESS": "http://127.0.0.1:9/v1"},
            secrets={"CONTRACT_KEY": "contract-secret"},
            options=["--contract-option"],
        )
        request = LaunchRequest("s1", "/work", "source-model", source=source)

        launch = await harness.launch(request, place)

        assert launch.environment["CONTRACT_ADDRESS"] == "http://127.0.0.1:9/v1"
        assert launch.environment["CONTRACT_KEY"] == "contract-secret"
        assert "--contract-option" in launch.command
        assert "contract-secret" not in launch.command

    @pytest.mark.anyio
    async def test_a_resume_is_done_as_declared(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        if not harness.capabilities.resume:
            with pytest.raises(ValueError, match="resume"):
                await harness.launch(LaunchRequest("s2", "/work", resume="earlier"), place)
            return
        async with self.started(harness, place, drive) as (session, driver):
            await driver.play(Takes(FIX), Says("Done.", usage("r1")), Finishes())
            await until(session, "idle")
            conversation = await session.conversation()
        assert conversation

        resumed = LaunchRequest("s2", "/work/contract", resume=conversation)
        async with self.started(harness, place, drive, resumed) as (session, driver):
            await driver.play(Takes(ALSO))
            await until(session, "working")

            assert await session.conversation() == conversation

    @pytest.mark.anyio
    async def test_a_full_turn_reads_back_in_order_with_usage_counted_once(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        first, second = usage("r1"), usage("r2", output=7)
        async with self.started(harness, place, drive) as (session, driver):
            events = session.events()

            assert await session.send(FIX) == "delivered"
            await driver.play(Takes(FIX))
            await until(session, "working")
            await driver.play(
                Says("Let me look.", first),
                Calls("read", '{"path": "test_app.py"}', "c1", first),
                Returns("c1", "def test_app(): ..."),
                Says("Fixed.", second),
                Finishes(),
            )
            got = await take(events, 5)
            await until(session, "idle")

            assert told(got) == [
                ("person", FIX),
                ("assistant", "Let me look."),
                ("tool-call", got[2].text),
                ("tool-result", "def test_app(): ..."),
                ("assistant", "Fixed."),
            ]
            assert json.loads(got[2].text) == {"path": "test_app.py"}
            assert (got[2].tool, got[2].call, got[3].call) == ("read", "c1", "c1")
            assert [event.reply for event in got] == [None, "r1", "r1", None, "r2"]
            assert len({event.id for event in got}) == len(got)
            assert [replace(u, at=None) for u in await session.usage()] == [first, second]
            assert first.input == first.fresh_input + first.cache_write + first.cache_read
            assert await driver.received() == [FIX]

    @pytest.mark.anyio
    async def test_each_reply_names_the_effort_its_harness_recorded_and_no_other(
        self,
        harness: Harness,
        place: Place,
        drive: Drive,
        records_effort: bool,  # noqa: FBT001 - a fixture of the suite
    ) -> None:
        high, unrecorded = replace(usage("r1"), effort="high"), usage("r2")
        async with self.started(harness, place, drive) as (session, driver):
            assert await session.send(FIX) == "delivered"
            await driver.play(Takes(FIX))
            await until(session, "working")
            await driver.play(Says("Let me look.", high), Says("Fixed.", unrecorded), Finishes())
            await until_text(session.events(), "Fixed.")
            await until(session, "idle")

            efforts = {reply.reply: reply.effort for reply in await session.usage()}
        assert efforts == {"r1": "high" if records_effort else None, "r2": None}

    @pytest.mark.anyio
    async def test_its_ids_are_the_same_when_opened_again(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        running = await self.launched(harness, place)
        async with harness.open(running, place) as session:
            await drive(running).play(Takes(FIX), Says("Fixed.", usage("r1")), Finishes())
            first = await take(session.events(), 2)
            await until(session, "idle")

        async with harness.open(running, place) as again:
            assert await take(again.events(), 2) == first

    @pytest.fixture(params=[pytest.param("Which test: the first or the second?", id="plain")])
    def final_question(self, request: pytest.FixtureRequest) -> str:
        return str(request.param)

    @pytest.mark.anyio
    async def test_a_turn_that_ends_with_a_question_waits_for_the_person(
        self, harness: Harness, place: Place, drive: Drive, final_question: str
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await driver.play(Takes(FIX), Asks(final_question, usage("r1")), Finishes())

            await until(session, "waiting", "question")
            assert any(final_question in event.text for event in await take(session.events(), 2))
            assert await session.send("The first.") == "delivered"

    @pytest.mark.anyio
    async def test_a_tool_that_needs_permission_waits_for_the_person(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await driver.play(
                Takes(FIX), AsksPermission("bash", '{"command": "make"}', "c1", usage("r1"))
            )
            await until(session, "waiting", "permission")

            await driver.play(Returns("c1", "built"))
            await until(session, "working")

    @pytest.mark.anyio
    async def test_a_client_joining_late_gets_the_history_then_new_events(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            early = session.events()
            await driver.play(Takes(FIX), Says("One.", usage("r1")))
            await take(early, 2)

            late = session.events()
            history = await take(late, 1)
            await driver.play(Says("Two.", usage("r1")), Finishes())
            rest = await until_text(late, "Two.")

            assert told(history + rest) == [
                ("person", FIX),
                ("assistant", "One."),
                ("assistant", "Two."),
            ]
            assert len({event.id for event in history + rest}) == len(history + rest)

    @pytest.mark.anyio
    async def test_reading_after_an_event_continues_from_it(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await driver.play(Takes(FIX), Says("One.", usage("r1")), Says("Two.", usage("r1")))
            first, *_ = await take(session.events(), 3)

            assert told(await take(session.events(first.id), 2)) == [
                ("assistant", "One."),
                ("assistant", "Two."),
            ]
            with pytest.raises(ValueError, match="no-such-event"):
                await anext(session.events("no-such-event"))

    @pytest.mark.anyio
    async def test_a_message_to_a_working_agent_is_queued_and_shown_once(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await session.send(FIX)
            await driver.play(Takes(FIX))
            await until(session, "working")

            waiting = await offer(session, ALSO)
            assert waiting in (None, "queued")
            if waiting is None:
                assert await driver.received() == [FIX]
            await driver.play(
                Says("Fixed.", usage("r1")),
                Finishes(),
            )
            if waiting is None:
                await until(session, "idle")
                assert await offer(session, ALSO) == "delivered"
            await driver.play(
                Takes(ALSO),
                Says("Linted.", usage("r2")),
                Finishes(),
            )
            got = await until_text(session.events(), "Linted.")

            assert [text for kind, text in told(got) if kind == "person"] == [FIX, ALSO]
            assert await driver.received() == [FIX, ALSO]

    @pytest.mark.anyio
    async def test_messages_are_taken_in_the_order_given_each_with_its_own_text(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await session.send(FIX)
            await driver.play(Takes(FIX))
            await until(session, "working")

            waiting = await offer(session, AGAIN)
            assert waiting in (None, "queued")
            await driver.play(
                Says("Fixed.", usage("r1")),
                Finishes(),
            )
            if waiting is None:
                await until(session, "idle")
                assert await offer(session, AGAIN) == "delivered"
            await driver.play(
                Takes(AGAIN),
                Says("Checked.", usage("r2")),
                Finishes(),
            )
            await until_text(session.events(), "Checked.")
            await until(session, "idle")
            assert await offer(session, AGAIN) in ("delivered", "queued")
            await driver.play(
                Takes(AGAIN),
                Says("Checked twice.", usage("r3")),
                Finishes(),
            )
            got = await until_text(session.events(), "Checked twice.")

            people = [event for event in got if event.kind == "person"]
            assert [event.text.strip() for event in people] == [FIX, AGAIN, AGAIN]
            assert len({event.id for event in people}) == len(people)
            assert await driver.received() == [FIX, AGAIN, AGAIN]

    @pytest.mark.anyio
    async def test_stopping_ends_the_turn(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await session.send(FIX)
            await driver.play(Takes(FIX), Says("Let me look.", usage("r1")))
            await until(session, "working")

            await session.stop()
            assert await driver.stops() == 1
            await driver.play(Interrupted())
            await until(session, "idle")

    @pytest.mark.anyio
    async def test_stopping_an_idle_agent_does_nothing(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await driver.play(Takes(FIX), Says("Fixed.", usage("r1")), Finishes())
            await until(session, "idle")

            await session.stop()

            assert await driver.stops() == 0
            assert (await session.state()).activity == "idle"

    @pytest.mark.anyio
    async def test_an_ended_agent_ends_its_streams_and_takes_no_messages(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await driver.play(Takes(FIX), Says("Bye.", usage("r1")), Ends())
            await until(session, "ended")

            assert told(await to_the_end(session.events())) == [
                ("person", FIX),
                ("assistant", "Bye."),
            ]
            assert [state.activity for state in await to_the_end(session.states())] == ["ended"]
            with pytest.raises(SessionEndedError):
                await session.send(ALSO)

    @pytest.mark.anyio
    async def test_ending_the_agent_ends_it_once(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            await driver.play(Takes(FIX), Says("Fixed.", usage("r1")), Finishes())
            await until(session, "idle")

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(session.end)
                await driver.play(Ends())
            await until(session, "ended")
            await session.end()

            assert (await session.state()).activity == "ended"

    @pytest.mark.anyio
    async def test_each_state_says_when_it_began(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            states = session.states()
            await driver.play(Takes(FIX), Says("Fixed.", usage("r1")), Finishes(), Ends())
            seen = await to_the_end(states)

            assert [state.activity for state in seen][-3:] == ["working", "idle", "ended"]
            assert all(a != b for a, b in pairwise(seen))
            assert [state.since for state in seen] == sorted(state.since for state in seen)

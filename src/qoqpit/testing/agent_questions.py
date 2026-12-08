"""The shared checks for a harness that answers its agent's questions from the chat
(`AnsweringSession`).

A harness runs them by naming itself, its place and a question driver, which makes its
agent ask as the harness's own program shows and records it, and reads what was typed:

    class TestMyAgentQuestions(AgentQuestionsContract):
        @pytest.fixture
        def harness(self) -> Harness:
            return MyHarness()

        @pytest.fixture(params=["question", "permission"])
        def kind(self, request: pytest.FixtureRequest) -> str:
            return str(request.param)

        @pytest.fixture
        def ask(self, place: Place) -> Ask:
            return lambda running: MyQuestionDriver(place, running)

The checks know only the harness contract: each question shows with the agent's own
choices, an answer types the harness's keys once and only into the question shown, and
a question that changed, went away or was never read is answered by nothing.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Protocol

import anyio
import pytest

from qoqpit.kernel.harnesses import AgentState, Harness, HarnessSession, LaunchRequest, Running
from qoqpit.kernel.places import Place, TerminalSpec
from qoqpit.kernel.questions import AnsweringSession, Question, QuestionChangedError, same
from qoqpit.testing.harness_events import TIMEOUT
from qoqpit.testing.places import FakePlace

TYPED = "Use the other file"


class QuestionDriver(Protocol):
    """Makes a session's agent ask, and tells what was typed into its terminal."""

    async def ask(self, kind: str) -> Question:
        """Make the agent ask a question of a kind, as its program shows and records it;
        the question the harness reads, without its id."""
        ...

    async def change(self) -> None:
        """Show another question in place of the one asked."""
        ...

    async def answer_in_terminal(self) -> None:
        """Answer the question in the terminal, as the person would; the agent works on."""
        ...

    async def unrecognised(self) -> None:
        """Make the agent wait on a screen the harness does not read as a question."""
        ...

    def typed(self) -> bytes:
        """What was typed into the agent's terminal since it last asked."""
        ...

    def keys(self, choice: int | None, text: str | None) -> bytes:
        """What the program takes as that answer to its question, as typed."""
        ...

    def refused(self) -> bytes:
        """What a refused answer may have typed besides nothing: the keys that bring a
        question kept aside forward to read it and put it back, where the program keeps one."""
        ...


Ask = Callable[[Running], QuestionDriver]
"""Makes the question driver of a session that was launched and opened."""


async def asked(session: HarnessSession, shows: Callable[[AgentState], bool]) -> AgentState:
    with anyio.fail_after(TIMEOUT):
        async for state in session.states():
            if shows(state):
                return state
    pytest.fail("the states ended before the question")


def showing(question: Question | None) -> Callable[[AgentState], bool]:
    """Whether a state shows a question with the words and choices of `question`, or none."""
    return lambda state: same(state.question, question) if question else state.question is None


def another(state: AgentState, id: str) -> bool:
    """Whether a state shows a question, other than the showing `id`."""
    return state.question is not None and state.question.id != id


class AgentQuestionsContract:
    @pytest.fixture
    def harness(self) -> Harness:
        raise NotImplementedError("a subclass names the implementation in this fixture")

    @pytest.fixture
    def place(self) -> Place:
        return FakePlace()

    @pytest.fixture
    def kind(self) -> str:
        """A kind of question the harness's program asks, such as `question` or
        `permission`; a subclass names each one as a parameter of this fixture."""
        raise NotImplementedError("a subclass names the kinds of question in this fixture")

    @pytest.fixture
    def ask(self, place: Place) -> Ask:
        raise NotImplementedError("a subclass names its question driver in this fixture")

    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"

    @asynccontextmanager
    async def started(
        self, harness: Harness, place: Place, ask: Ask
    ) -> AsyncIterator[tuple[AnsweringSession, HarnessSession, QuestionDriver]]:
        """Launch a session as the kernel will, open it and make its question driver."""
        request = LaunchRequest("asks", "/work/asks")
        launch = await harness.launch(request, place)
        spec = launch.terminal(request.session)
        assert isinstance(spec, TerminalSpec)
        terminal = await place.start(spec)
        running = Running(request.session, launch, terminal.name)
        async with harness.open(running, place) as opened:
            assert isinstance(opened, AnsweringSession)
            yield opened, opened, ask(running)

    @pytest.mark.anyio
    async def test_each_question_shows_with_the_agents_own_choices(
        self, harness: Harness, place: Place, ask: Ask, kind: str
    ) -> None:
        async with self.started(harness, place, ask) as (_, session, driver):
            question = await driver.ask(kind)
            state = await asked(session, showing(question))

            assert state.question is not None
            assert (state.activity, state.waiting_for) == ("waiting", question.asks)
            assert state.question.id
            assert question.choices

    @pytest.mark.anyio
    async def test_an_answer_types_its_keys_once_and_a_second_press_sends_nothing(
        self, harness: Harness, place: Place, ask: Ask, kind: str
    ) -> None:
        async with self.started(harness, place, ask) as (answering, session, driver):
            question = await driver.ask(kind)
            shown = (await asked(session, showing(question))).question
            assert shown is not None
            results: list[str | Exception] = []

            async def press(results: list[str | Exception] = results, id: str = shown.id) -> None:
                try:
                    results.append(await answering.answer(id, 0, None))
                except QuestionChangedError as error:
                    results.append(error)

            async with anyio.create_task_group() as presses:
                presses.start_soon(press)
                presses.start_soon(press)

            assert results[0] == question.choices[0].label
            assert isinstance(results[1], QuestionChangedError)
            assert driver.typed() == driver.keys(0, None)
            assert (await session.state()).question is None

    @pytest.mark.anyio
    async def test_an_answer_in_the_persons_words_where_the_question_takes_them(
        self, harness: Harness, place: Place, ask: Ask, kind: str
    ) -> None:
        async with self.started(harness, place, ask) as (answering, session, driver):
            question = await driver.ask(kind)
            shown = (await asked(session, showing(question))).question
            assert shown is not None
            if not question.typed:
                with pytest.raises(ValueError, match="no typed answer"):
                    await answering.answer(shown.id, None, TYPED)
                assert driver.typed() == b""
                return
            assert await answering.answer(shown.id, None, f" {TYPED} ") == TYPED
            assert driver.typed() == driver.keys(None, TYPED)

    @pytest.mark.anyio
    async def test_a_choice_the_question_does_not_offer_sends_nothing(
        self, harness: Harness, place: Place, ask: Ask, kind: str
    ) -> None:
        async with self.started(harness, place, ask) as (answering, session, driver):
            question = await driver.ask(kind)
            shown = (await asked(session, showing(question))).question
            assert shown is not None

            with pytest.raises(ValueError, match="Choose one"):
                await answering.answer(shown.id, len(question.choices), None)
            assert driver.typed() == b""
            assert same((await session.state()).question, question)

    @pytest.mark.anyio
    async def test_a_question_that_changed_is_not_answered_and_the_new_one_shows(
        self, harness: Harness, place: Place, ask: Ask, kind: str
    ) -> None:
        async with self.started(harness, place, ask) as (answering, session, driver):
            question = await driver.ask(kind)
            shown = (await asked(session, showing(question))).question
            assert shown is not None
            await driver.change()

            with pytest.raises(QuestionChangedError):
                await answering.answer(shown.id, 0, None)
            assert driver.typed() in {b"", driver.refused()}
            old = shown.id
            now = await asked(session, lambda state: another(state, old))
            assert now.question is not None
            assert not same(now.question, question)

    @pytest.mark.anyio
    async def test_a_question_answered_in_the_terminal_goes_away_and_takes_no_answer(
        self, harness: Harness, place: Place, ask: Ask, kind: str
    ) -> None:
        async with self.started(harness, place, ask) as (answering, session, driver):
            question = await driver.ask(kind)
            shown = (await asked(session, showing(question))).question
            assert shown is not None
            await driver.answer_in_terminal()

            await asked(session, lambda state: not state.question and state.activity != "waiting")
            with pytest.raises(QuestionChangedError):
                await answering.answer(shown.id, 0, None)
            assert driver.typed() == b""

    @pytest.mark.anyio
    async def test_a_wait_the_harness_cannot_read_shows_no_question(
        self, harness: Harness, place: Place, ask: Ask
    ) -> None:
        async with self.started(harness, place, ask) as (answering, session, driver):
            await driver.unrecognised()
            state = await asked(session, lambda state: state.activity == "waiting")

            assert state.question is None
            with pytest.raises(QuestionChangedError):
                await answering.answer("any", 0, None)
            assert driver.typed() == b""

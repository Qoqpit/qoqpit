"""Answering Codex's questions from the chat: the question contract, played on the screens
Codex 0.174.0 draws for its question tool, open or kept aside, and for an approval, with
the question tool's call in its session file."""

import json
from datetime import UTC, datetime

import pytest

from qoqpit.kernel.harnesses import ConversationEvent, Harness, LaunchRequest, Running, Usage
from qoqpit.kernel.places import Place, TerminalSpec
from qoqpit.kernel.questions import AnsweringSession, QuestionChangedError
from qoqpit.plugin_api import Question, choice, moves
from qoqpit.testing.agent_questions import TYPED, AgentQuestionsContract, Ask, asked, showing
from qoqpit.testing.fake_harness import Takes
from tests.codex import BOX, CodexDriver, CodexPlace, codex, load, recorded
from tests.test_claude_code_questions import LONG

pytestmark = pytest.mark.anyio
OPEN, CLOSE = b"\x1b[1;2D", b"\x1b[1;2C"
TITLE = "Create an empty file named `{}` in this folder?"
APPROVAL = (
    "  Would you like to run the following command?\r\n\r\n"
    "  $ {}\r\n\r\n"
    "\u203a 1. Yes, proceed (y)\r\n"
    "  2. Yes, and don't ask again for this command (p)\r\n"
    "  3. No, and tell Codex what to do differently (esc)\r\n\r\n"
    "  Press enter to confirm or esc to cancel\r\n"
)
question_of = load("questions").question_of
WAITING = "  Update available\r\n\r\n  Press enter to continue\r\n"
REPLACED = "rm -rf build"


def approval(command: str) -> bytes:
    return f"• Ran the tests\r\n\r\n\r\n{APPROVAL.format(command)}".encode()


def form(name: str, kept: str = "question-open.ansi") -> bytes:
    return recorded(kept).replace(b"probe.txt", name.encode())


def question(name: str) -> Question:
    return Question(
        "question",
        TITLE.format(name).replace("`", ""),
        choices=(choice("Yes"), choice("No")),
        typed=True,
    )


class CodexQuestions:
    """Plays Codex's questions: the question tool's call in its session file and the
    screen of its terminal, which brings a question kept aside forward on shift+←."""

    def __init__(self, place: CodexPlace, running: Running) -> None:
        self.codex = CodexDriver(place, running)
        self.terminal = self.codex.terminal
        self.shown, self.opened, self.kind, self.start = BOX.encode(), b"", "question", 0
        self.terminal.capture = lambda _keys: self.screen()
        self.codex.step(Takes("Ask me before you create the file."))
        self.calls = 0

    def screen(self) -> bytes:
        """The shown screen, the form once brought forward, or Codex's field once the answer's
        keys reach it, as recorded, and the contract's words in it."""
        typed = self.typed()
        shown = self.opened if OPEN in typed and not typed.endswith(CLOSE) else self.shown
        if shown != form("probe.txt"):
            return shown
        if typed.endswith(moves(0, 2) + TYPED.encode()):
            return recorded("question-typed.ansi")
        return recorded("question-field.ansi") if typed.endswith(moves(0, 2)) else shown

    def call(self, name: str) -> None:
        self.calls += 1
        arguments = {"questions": [{"title": TITLE.format(name), "options": ["Yes", "No"]}]}
        usage = Usage(f"resp_{self.calls}", "model-sol", fresh_input=10, output=2)
        self.codex.call(
            "request_user_input_async", json.dumps(arguments), f"ask_{self.calls}", usage
        )

    async def ask(self, kind: str) -> Question:
        self.kind, self.start = kind, len(self.terminal.screen)
        if kind == "permission":
            self.shown = approval("ls")
            return Question(
                "permission",
                "Would you like to run the following command?",
                action="ls",
                choices=(
                    choice("Yes, proceed (y)"),
                    choice("Yes, and don't ask again for this command (p)"),
                    choice("No, and tell Codex what to do differently (esc)"),
                ),
            )
        self.call("probe.txt")
        self.opened = form("probe.txt")
        self.shown = form("probe.txt", "question-kept.ansi") if kind == "kept" else self.opened
        return question("probe.txt")

    async def change(self) -> None:
        if self.kind == "permission":
            self.shown = approval("rm probe.txt")
            return
        self.call("other.txt")
        self.opened = form("other.txt")
        self.shown = form("other.txt", "question-kept.ansi") if self.kind == "kept" else self.opened

    async def answer_in_terminal(self) -> None:
        self.shown = self.opened = BOX.encode()
        self.codex.step(Takes("Yes"))

    async def unrecognised(self) -> None:
        self.start = len(self.terminal.screen)
        self.shown = WAITING.encode()

    def typed(self) -> bytes:
        return bytes(self.terminal.screen[self.start :])

    def refused(self) -> bytes:
        return OPEN + CLOSE if self.kind == "kept" else b""

    def keys(self, choice: int | None, text: str | None) -> bytes:
        opening = OPEN if self.kind == "kept" else b""
        if text is not None:
            return opening + moves(0, 2) + text.encode() + b"\r\n"
        assert choice is not None
        return opening + moves(0, choice) + b"\r\n"


class TestCodexQuestions(AgentQuestionsContract):
    @pytest.fixture
    def harness(self) -> Harness:
        return codex()

    @pytest.fixture
    def place(self) -> Place:
        return CodexPlace()

    @pytest.fixture(params=["question", "kept", "permission"])
    def kind(self, request: pytest.FixtureRequest) -> str:
        return str(request.param)

    @pytest.fixture
    def ask(self, place: Place) -> Ask:
        assert isinstance(place, CodexPlace)
        return lambda running: CodexQuestions(place, running)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_a_kept_question_that_comes_forward_as_another_is_put_aside_unanswered() -> None:
    place, harness = CodexPlace(), codex()
    request = LaunchRequest("kept", "/work/kept")
    launch = await harness.launch(request, place)
    spec = launch.terminal(request.session)
    assert isinstance(spec, TerminalSpec)
    terminal = await place.start(spec)
    running = Running(request.session, launch, terminal.name)
    async with harness.open(running, place) as session:
        assert isinstance(session, AnsweringSession)
        driver = CodexQuestions(place, running)
        expected = await driver.ask("kept")
        shown = (await asked(session, showing(expected))).question
        assert shown is not None
        driver.opened = form("other.txt")

        with pytest.raises(QuestionChangedError):
            await session.answer(shown.id, 0, None)
        assert driver.typed() == OPEN + CLOSE


def test_a_question_the_session_file_does_not_hold_is_not_read() -> None:
    assert question_of(form("probe.txt"), []) is None
    assert question_of(form("probe.txt", "question-kept.ansi"), []) is None


async def answered_while_replaced(kind: str, choice: int | None, text: str | None) -> bytes:
    """What an answer typed when another question took the shown one's place after the
    answer's first key; the answer is refused."""
    place, harness = CodexPlace(), codex()
    request = LaunchRequest(kind, f"/work/{kind}")
    launch = await harness.launch(request, place)
    spec = launch.terminal(request.session)
    assert isinstance(spec, TerminalSpec)
    terminal = await place.start(spec)
    running = Running(request.session, launch, terminal.name)
    async with harness.open(running, place) as session:
        assert isinstance(session, AnsweringSession)
        driver = CodexQuestions(place, running)
        expected = await driver.ask(kind)
        shown = (await asked(session, showing(expected))).question
        assert shown is not None
        first = driver.screen
        driver.terminal.capture = lambda _keys: approval(REPLACED) if driver.typed() else first()

        with pytest.raises(QuestionChangedError):
            await session.answer(shown.id, choice, text)
        await asked(
            session, lambda state: state.question is not None and state.question.action == REPLACED
        )
        return driver.typed()


async def test_no_key_confirms_a_question_that_took_the_shown_ones_place() -> None:
    assert await answered_while_replaced("permission", 2, None) == moves(0, 2)


def rollout(title: str = TITLE.format("probe.txt")) -> list[ConversationEvent]:
    arguments = {"questions": [{"title": title, "options": ["Yes", "No"]}]}
    text = json.dumps(arguments)
    at = datetime.now(UTC)
    return [ConversationEvent("e1", "tool-call", at, text, "r1", "request_user_input", "c1")]


@pytest.mark.parametrize(
    ("screen", "words"),
    [
        pytest.param("question-open.ansi", None, id="cursor-on-a-choice"),
        pytest.param("question-field.ansi", "", id="other-chosen"),
        pytest.param("question-typed.ansi", TYPED, id="words"),
        pytest.param("question-typed-long.ansi", LONG, id="wrapped-words"),
        pytest.param("question-kept.ansi", None, id="kept-aside"),
    ],
)
def test_the_words_in_the_questions_own_row_are_read_off_the_whole_screen(
    screen: str, words: str | None
) -> None:
    found = question_of(form("probe.txt"), rollout())
    assert found is not None
    assert found.entered is not None

    again = question_of(recorded(screen), rollout())

    assert found.entered(recorded(screen)) == words
    assert again is not None
    assert again.question == question("probe.txt")
    other = question_of(recorded(screen), rollout(TITLE.format("other.txt")))
    assert other is None or other.opening


def test_a_question_kept_aside_is_read_while_codex_counts_its_wait() -> None:
    found = question_of(recorded("question-kept-timed.ansi"), rollout())

    assert found is not None
    assert found.opening == OPEN
    assert found.question == question("probe.txt")

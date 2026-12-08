"""Answering Copilot's questions from the chat: the question contract, played on the form
Copilot 1.0.121 draws for `ask_user` and on its permission box, with the requests in its
log."""

import json
import runpy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.harnesses import ConversationEvent, Harness, Running
from qoqpit.kernel.places import Place
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.plugin_api import Question, choice, moves
from qoqpit.testing.agent_questions import TYPED, AgentQuestionsContract, Ask
from tests.copilot_stand_in import PERMISSION, WORKING
from tests.test_claude_code_questions import LONG
from tests.test_copilot import CopilotPlace, Driver, load_harness

pytestmark = pytest.mark.usefixtures("copilot_cli")
FIXTURES = Path(__file__).parent / "fixtures" / "copilot"
question_of = runpy.run_path(str(BUILT_IN / "copilot" / "questions.py"))["question_of"]
MESSAGE = "Create an empty file {} in this folder?"
BOX = (
    "╭{rule}╮\n│ Run command │\n│ │\n│ {command} │\n│ │\n"
    "│ Do you want to run this command? │\n│ │\n"
    "│ \u276f 1. Yes │\n│   2. Yes, and approve {command} for the rest of the session │\n"
    "│   3. No, and tell Copilot what to do differently (Esc) │\n│ │\n"
    "│ ↑↓ to navigate · enter to select · esc to cancel │\n╰{rule}╯"
)


def form(name: str) -> bytes:
    return (FIXTURES / "question-form.ansi").read_bytes().replace(b"probe.txt", name.encode())


def permission(command: str) -> bytes:
    return BOX.format(rule="─" * 40, command=command).encode()


class CopilotQuestions:
    """Plays Copilot's questions: the requests in its log, and the screen of its terminal,
    which the stand-in's terminal clears to its message box on Enter."""

    def __init__(self, place: CopilotPlace, running: Running) -> None:
        assert running.terminal is not None
        self.place, self.name = place, running.terminal
        self.copilot: Driver = place.drivers[running.terminal]
        self.kind, self.start, self.calls = "question", 0, 0
        self.copilot.write("user.message", {"content": "Ask me before you create the file."})
        self.show(WORKING)
        self.place.terminals_by_name[self.name].capture = self.field

    def field(self, shown: bytes) -> bytes:
        """The shown screen, or Copilot's field below the form once the answer's keys reach
        it, as recorded, and the contract's words in it."""
        if shown != form("probe.txt"):
            return shown
        typed = self.typed()
        if typed.endswith(moves(1, 2) + TYPED.encode()):
            return (FIXTURES / "question-typed.ansi").read_bytes()
        return (
            (FIXTURES / "question-field.ansi").read_bytes()
            if typed.endswith(moves(1, 2))
            else shown
        )

    def show(self, screen: bytes | str) -> None:
        if isinstance(screen, str):
            self.copilot.screen(screen)
            return
        self.place.terminals_by_name[self.name].screen[:] = screen

    def request(self, kind: str, name: str) -> None:
        self.calls += 1
        if kind == "permission":
            self.copilot.write("permission.requested", {"requestId": f"permission-{self.calls}"})
            self.show(permission(name))
            return
        field: dict[str, Any] = {"type": "string", "title": "Choice", "enum": ["Yes", "No"]}
        arguments: dict[str, object] = {
            "message": MESSAGE.format(name),
            "requestedSchema": {"type": "object", "properties": {"choice": field}},
        }
        tool = {"toolCallId": f"ask-{self.calls}", "name": "ask_user", "arguments": arguments}
        self.copilot.write(
            "assistant.message", {"messageId": f"m{self.calls}", "toolRequests": [tool]}
        )
        self.show(form(name))

    def complete(self) -> None:
        if self.kind == "permission":
            result: dict[str, object] = {
                "requestId": f"permission-{self.calls}",
                "result": {"kind": "approved"},
            }
            self.copilot.write("permission.completed", result)
        else:
            self.copilot.write("tool.execution_complete", {"toolCallId": f"ask-{self.calls}"})

    async def ask(self, kind: str) -> Question:
        self.kind, self.start = kind, len(self.place.typed[self.name])
        self.request(kind, "ls" if kind == "permission" else "probe.txt")
        if kind == "permission":
            return Question(
                "permission",
                "Run command",
                ("ls", "Do you want to run this command?"),
                choices=(
                    choice("Yes"),
                    choice("Yes, and approve ls for the rest of the session"),
                    choice("No, and tell Copilot what to do differently (Esc)"),
                ),
            )
        return Question(
            "question",
            MESSAGE.format("probe.txt"),
            choices=(choice("Yes"), choice("No")),
            typed=True,
        )

    async def change(self) -> None:
        self.complete()
        self.request(self.kind, "rm probe.txt" if self.kind == "permission" else "other.txt")

    async def answer_in_terminal(self) -> None:
        self.complete()
        self.show(WORKING)

    async def unrecognised(self) -> None:
        self.start = len(self.place.typed[self.name])
        self.copilot.write("permission.requested", {"requestId": "unread"})
        self.show(PERMISSION)

    def typed(self) -> bytes:
        return b"".join(self.place.typed[self.name][self.start :])

    def refused(self) -> bytes:
        return b""

    def keys(self, choice: int | None, text: str | None) -> bytes:
        if self.kind == "permission":
            assert choice is not None
            return str(choice + 1).encode()
        if text is not None:
            return moves(1, 2) + text.encode() + b"\r"
        assert choice is not None
        return moves(1, choice) + b"\r"


class TestCopilotQuestions(AgentQuestionsContract):
    @pytest.fixture
    def harness(self) -> Harness:
        return anyio.run(load_harness)

    @pytest.fixture
    def place(self) -> Place:
        return CopilotPlace()

    @pytest.fixture(params=["question", "permission"])
    def kind(self, request: pytest.FixtureRequest) -> str:
        return str(request.param)

    @pytest.fixture
    def ask(self, place: Place) -> Ask:
        assert isinstance(place, CopilotPlace)
        return lambda running: CopilotQuestions(place, running)


def asked(*fields: dict[str, Any]) -> ConversationEvent:
    properties = {f"field{at}": field for at, field in enumerate(fields)}
    arguments = {
        "message": MESSAGE.format("probe.txt"),
        "requestedSchema": {"properties": properties},
    }
    text = json.dumps(arguments)
    return ConversationEvent("e1", "tool-call", datetime.now(UTC), text, "m1", "ask_user", "ask-1")


CHOICE = {"type": "string", "title": "Choice", "enum": ["Yes", "No"]}


@pytest.mark.parametrize(
    ("events", "questions", "permissions"),
    [
        pytest.param([asked(CHOICE)], set(), set(), id="answered-in-the-log"),
        pytest.param([asked(CHOICE, CHOICE)], {"ask-1"}, set(), id="two-fields"),
        pytest.param([asked({**CHOICE, "enum": ["Yes"]})], {"ask-1"}, set(), id="one-choice"),
        pytest.param([asked({"type": "string"})], {"ask-1"}, set(), id="free-text"),
        pytest.param([asked(CHOICE)], {"ask-1"}, {"p1"}, id="with-a-permission"),
    ],
)
def test_a_form_the_log_does_not_ask_as_one_choice_field_is_not_read(
    events: list[ConversationEvent], questions: set[str], permissions: set[str]
) -> None:
    assert question_of(form("probe.txt"), events, questions, permissions) is None
    assert question_of(form("probe.txt"), [asked(CHOICE)], {"ask-1"}, set()) is not None


def test_a_permission_box_is_read_only_while_the_log_has_one_request() -> None:
    assert question_of(permission("ls"), [], set(), {"p1"}) is not None
    assert question_of(permission("ls"), [], set(), {"p1", "p2"}) is None
    assert question_of(permission("ls"), [], set(), set()) is None
    assert question_of(PERMISSION.encode(), [], set(), {"p1"}) is None


@pytest.mark.parametrize(
    ("screen", "words"),
    [
        pytest.param("question-form.ansi", None, id="cursor-on-a-choice"),
        pytest.param("question-field.ansi", "", id="field-chosen"),
        pytest.param("question-typed.ansi", TYPED, id="words"),
        pytest.param("question-typed-long.ansi", LONG, id="wrapped-words"),
    ],
)
def test_the_words_in_the_field_below_the_form_are_read_off_the_whole_screen(
    screen: str, words: str | None
) -> None:
    events = [asked(CHOICE)]
    found = question_of(form("probe.txt"), events, {"ask-1"}, set())
    assert found is not None
    assert found.entered is not None
    recording = (FIXTURES / screen).read_bytes()

    again = question_of(recording, events, {"ask-1"}, set())

    assert found.entered(recording) == words
    assert again is not None
    assert again.question == found.question
    assert found.entered(permission("ls")) is None

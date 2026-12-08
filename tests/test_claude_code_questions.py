"""Answering Claude Code's questions from the chat: the question contract, played on the
screens Claude Code 2.1.339 draws for its question tool and for a permission, and its
hooks' events."""

import pytest

from qoqpit.kernel.harnesses import Harness, Running
from qoqpit.kernel.places import Place
from qoqpit.plugin_api import Question, choice, moves
from qoqpit.testing.agent_questions import TYPED, AgentQuestionsContract, Ask
from qoqpit.testing.places import FakePlace
from tests.claude_code import RULE, ClaudeDriver, claude_code, load, recorded

IDLE = f"{RULE}\r\n\u276f \r\n{RULE}\r\n".encode()
DASHED = "╌" * 30
question_of = load("questions").question_of
SCREENS = {"question": "question-ask.ansi", "permission": "question-permission.ansi"}
ASKED = {
    "question": Question(
        "question",
        "Ask · Create file",
        ("Create an empty file probe.txt in this folder?",),
        choices=(
            choice("Yes", "Create an empty probe.txt in the current folder."),
            choice("No", "Do nothing."),
        ),
        typed=True,
    ),
    "permission": Question(
        "permission",
        "Bash command",
        ("Create probe-dir directory", "Do you want to proceed?"),
        "mkdir probe-dir",
        (
            choice("Yes"),
            choice("Yes, and always allow access to /work/questions from this project"),
            choice("Yes, and switch to auto mode · auto mode handles these prompts for you"),
            choice("No"),
        ),
    ),
}
TOOLS = {
    "question": ("AskUserQuestion", {"questions": [{"question": "Create a file?"}]}),
    "permission": ("Bash", {"command": "mkdir probe-dir"}),
}


def field(typed: bytes, reach: bytes) -> bytes | None:
    """Claude Code's question with its cursor on the row of the person's words, as recorded,
    once `typed` ends with the keys that reach it, or with them and the contract's words."""
    if typed.endswith(reach + TYPED.encode()):
        return recorded("question-typed.ansi")
    return recorded("question-field.ansi") if typed.endswith(reach) else None


class ClaudeQuestions:
    """Plays Claude Code's questions: its hooks' events, and the screen its terminal shows
    whatever is typed."""

    def __init__(self, place: FakePlace, running: Running) -> None:
        assert running.terminal is not None
        self.claude = ClaudeDriver(place, running)
        self.terminal = place.terminals_by_name[running.terminal]
        self.shown, self.kind, self.start = IDLE, "question", 0
        self.terminal.capture = lambda _keys: self.screen()

    def screen(self) -> bytes:
        """The shown screen, or Claude Code's field once the answer's keys reach it."""
        if self.shown != recorded(SCREENS["question"]):
            return self.shown
        return field(self.typed(), moves(0, 2)) or self.shown

    async def ask(self, kind: str) -> Question:
        self.kind, self.start = kind, len(self.terminal.screen)
        self.shown = recorded(SCREENS[kind])
        tool, given = TOOLS[kind]
        self.claude.hook("PreToolUse", tool_name=tool, tool_input=given)
        if kind == "permission":
            self.claude.hook("PermissionRequest", tool_name=tool, tool_input=given)
        return ASKED[kind]

    async def change(self) -> None:
        other = "permission" if self.kind == "question" else "question"
        self.shown = recorded(SCREENS[other])

    async def answer_in_terminal(self) -> None:
        self.shown = IDLE
        self.claude.hook("PreToolUse", tool_name="Bash", tool_input={"command": "ls"})

    async def unrecognised(self) -> None:
        self.start = len(self.terminal.screen)
        self.shown = IDLE
        self.claude.hook("PermissionRequest", tool_name="Bash", tool_input={"command": "ls"})

    def typed(self) -> bytes:
        return bytes(self.terminal.screen[self.start :])

    def refused(self) -> bytes:
        return b""

    def keys(self, choice: int | None, text: str | None) -> bytes:
        if text is not None:
            return moves(0, 2) + text.encode() + b"\r\n"
        assert choice is not None
        return str(choice + 1).encode()


class TestClaudeCodeQuestions(AgentQuestionsContract):
    @pytest.fixture
    def harness(self) -> Harness:
        return claude_code()

    @pytest.fixture(params=["question", "permission"])
    def kind(self, request: pytest.FixtureRequest) -> str:
        return str(request.param)

    @pytest.fixture
    def ask(self, place: Place) -> Ask:
        assert isinstance(place, FakePlace)
        return lambda running: ClaudeQuestions(place, running)


@pytest.mark.parametrize(
    ("screen", "asks"),
    [
        pytest.param(IDLE, "question", id="the-message-box"),
        pytest.param(
            recorded(SCREENS["question"]).replace(b"Esc to cancel", b"Esc to"),
            "question",
            id="without-its-hint",
        ),
        pytest.param(
            recorded(SCREENS["question"]).replace(b"2.\x1b[39m No", b"3.\x1b[39m No"),
            "question",
            id="rows-out-of-order",
        ),
        pytest.param(
            recorded(SCREENS["question"]).replace(b"153m\xe2\x9d\xaf", b"153m "),
            "question",
            id="no-cursor",
        ),
        pytest.param(
            recorded(SCREENS["question"]).replace(b"Create file", "☐ Create file".encode()),
            "question",
            id="several-questions",
        ),
        pytest.param(
            recorded(SCREENS["permission"]).replace(
                b"\x1b[39m Do", f"{DASHED}\n\x1b[39m Do".encode()
            ),
            "permission",
            id="one-dashed-rule-too-many",
        ),
    ],
)
def test_a_screen_that_is_not_a_whole_question_is_not_one(screen: bytes, asks: str) -> None:
    assert question_of(screen, asks) is None


def test_a_wider_choice_keeps_the_agents_words_and_is_marked() -> None:
    found = question_of(recorded(SCREENS["permission"]), "permission")

    assert found is not None
    assert [(item.label, item.wider) for item in found.question.choices] == [
        ("Yes", False),
        ("Yes, and always allow access to /work/questions from this project", True),
        ("Yes, and switch to auto mode · auto mode handles these prompts for you", True),
        ("No", False),
    ]
    assert found.keys(1, None) == [b"2"]


LONG = (
    "Use the other file instead: the one named notes-draft.txt in the docs folder, "
    "and keep its first line exactly as it is now."
)
"""The longer words in the recorded field, wrapped over two rows at 80 columns."""


@pytest.mark.parametrize(
    ("screen", "words"),
    [
        pytest.param("question-ask.ansi", None, id="cursor-on-a-choice"),
        pytest.param("question-field.ansi", "", id="field-chosen"),
        pytest.param("question-typed.ansi", TYPED, id="words"),
        pytest.param("question-typed-long.ansi", LONG, id="wrapped-words"),
        pytest.param("question-typed-wide.ansi", TYPED, id="words-at-150-columns"),
        pytest.param("question-permission.ansi", None, id="another-question"),
    ],
)
def test_the_words_in_the_questions_field_are_read_off_the_whole_screen(
    screen: str, words: str | None
) -> None:
    found = question_of(recorded(SCREENS["question"]), "question")
    assert found is not None
    assert found.entered is not None

    again = question_of(recorded(screen), "question")

    assert found.entered(recorded(screen)) == words
    if words is not None:
        assert again is not None
        assert again.question == ASKED["question"]

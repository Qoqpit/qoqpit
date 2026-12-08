"""The person's words answered on an agent's screen, with a stand-in terminal and a
stand-in reader that knows the question's field: the key that sends the words goes only
when the whole screen shows exactly them in that field, and otherwise they stay typed and
unsent, for the terminal. A reader that does not know its field takes no words."""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import pytest

from qoqpit.kernel.harness_logs import HarnessHistory
from qoqpit.kernel.questions import Found, Question, WordsUnsentError, choice
from qoqpit.kernel.screen_questions import answer_on_screen

pytestmark = pytest.mark.anyio
DOWN, ENTER = b"\x1b[B", b"\r"
WORDS = "Use the other file"
FIELD = "3. > "


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def asking(title: str, entered: str = "") -> bytes:
    """A screen of the question `title`, its field holding `entered`."""
    return f"? {title}\n1. Yes\n2. No\n{FIELD}{entered}".encode()


def reader(*, field_known: bool = True) -> Callable[[bytes], Found | None]:
    def read(screen: bytes) -> Found | None:
        lines = screen.decode().split("\n")
        if len(lines) != 4 or not lines[0].startswith("? ") or not lines[3].startswith(FIELD):
            return None
        title = lines[0].removeprefix("? ")
        question = Question("question", title, choices=(choice("Yes"), choice("No")), typed=True)

        def keys(picked: int | None, text: str | None) -> Sequence[bytes]:
            if text is not None:
                return [DOWN * 2, " ".join(text.split()).encode(), ENTER]
            return [] if picked is None else [str(picked + 1).encode()]

        def entered(again: bytes) -> str | None:
            shown = again.decode().split("\n")
            if len(shown) != 4 or shown[0] != lines[0] or not shown[3].startswith(FIELD):
                return None
            return shown[3].removeprefix(FIELD)

        return Found(question, keys, entered=entered if field_known else None)

    return read


@dataclass
class Terminal:
    """Draws the screen from what was typed into it."""

    draw: Callable[[bytes], bytes]
    typed: bytearray = field(default_factory=bytearray)

    @asynccontextmanager
    async def attach(self) -> AsyncIterator["Terminal"]:
        yield self

    async def read(self) -> bytes:
        return self.draw(bytes(self.typed))

    async def send(self, data: bytes) -> None:
        self.typed += data

    async def resize(self, width: int, height: int) -> None: ...


def field_of(typed: bytes) -> str:
    """What the stand-in agent shows in its field: the words typed after the arrows."""
    return typed.removeprefix(DOWN * 2).decode() if typed.startswith(DOWN * 2) else ""


def shown(history: HarnessHistory, screen: bytes) -> Question:
    history.look(screen)
    assert history.asked.shown is not None
    return history.asked.shown


async def test_the_words_shown_in_the_questions_field_are_sent() -> None:
    history = HarnessHistory(reader())
    terminal = Terminal(lambda typed: asking("Which file?", field_of(typed)))
    question = shown(history, await terminal.read())

    words = await answer_on_screen(history, terminal.attach, (question.id, None, f" {WORDS} "))

    assert question.typed is True
    assert words == WORDS
    assert bytes(terminal.typed) == DOWN * 2 + WORDS.encode() + ENTER
    assert history.asked.shown is None


async def test_no_enter_goes_once_another_question_shows_after_the_words() -> None:
    history = HarnessHistory(reader())

    def draw(typed: bytes) -> bytes:
        return (
            asking("Delete the build?", WORDS) if WORDS.encode() in typed else asking("Which file?")
        )

    terminal = Terminal(draw)
    question = shown(history, await terminal.read())

    with pytest.raises(WordsUnsentError, match="typed in the agent's terminal but were not sent"):
        await answer_on_screen(history, terminal.attach, (question.id, None, WORDS))

    assert bytes(terminal.typed) == DOWN * 2 + WORDS.encode()


async def test_no_enter_goes_when_the_field_shows_other_words() -> None:
    history = HarnessHistory(reader())
    terminal = Terminal(lambda typed: asking("Which file?", field_of(typed).upper()))
    question = shown(history, await terminal.read())

    with pytest.raises(WordsUnsentError):
        await answer_on_screen(history, terminal.attach, (question.id, None, WORDS))

    assert not bytes(terminal.typed).endswith(ENTER)


async def test_no_enter_goes_when_the_screen_reads_no_field() -> None:
    history = HarnessHistory(reader())
    terminal = Terminal(
        lambda typed: b"Working..." if WORDS.encode() in typed else asking("Which file?")
    )
    question = shown(history, await terminal.read())

    with pytest.raises(WordsUnsentError):
        await answer_on_screen(history, terminal.attach, (question.id, None, WORDS))

    assert bytes(terminal.typed) == DOWN * 2 + WORDS.encode()


async def test_a_question_whose_field_the_reader_does_not_know_takes_only_its_choices() -> None:
    history = HarnessHistory(reader(field_known=False))
    terminal = Terminal(lambda typed: asking("Which file?", field_of(typed)))
    question = shown(history, await terminal.read())

    with pytest.raises(ValueError, match="no typed answer"):
        await answer_on_screen(history, terminal.attach, (question.id, None, WORDS))
    assert question.typed is False
    assert bytes(terminal.typed) == b""

    assert await answer_on_screen(history, terminal.attach, (question.id, 1, None)) == "No"
    assert bytes(terminal.typed) == b"2"

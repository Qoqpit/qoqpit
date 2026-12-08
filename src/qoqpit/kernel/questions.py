"""Questions an agent asks the person, shown in the chat and answered from it.

A harness reads a question from its own data or from the whole native screen, and
publishes it with the waiting state. Each showing of a question has an id of its own;
an answer names that id, and the harness sends its keys only after it has read the
same question again. The kernel and the page know the question's words and choices,
never the keys that answer it.
"""

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Literal, Protocol, runtime_checkable
from uuid import uuid4

from qoqpit.kernel.api.table import ApiModel

Asks = Literal["question", "permission"]
WIDER = (
    "always",
    "don't ask again",
    "do not ask again",
    "remember",
    "for this session",
    "for the session",
    "for the rest of",
    "for this project",
    "from this project",
    "allow all",
    "auto mode",
)
"""Words of a choice that allows more than the one action asked about."""
CHANGED = "The question changed; nothing was sent."
UNSENT = (
    "Your words are typed in the agent's terminal but were not sent: its screen did not show "
    "them in the question's field. Finish or clear them in the terminal."
)


@dataclass(frozen=True)
class Choice:
    label: str
    """The agent's own words for the choice."""
    detail: str = ""
    wider: bool = False
    """Whether it allows more than this one action, such as `always allow`."""


@dataclass(frozen=True)
class Question:
    asks: Asks
    title: str
    text: tuple[str, ...] = ()
    action: str = ""
    """For a permission, what the agent wants to do: the command, the file, the tool."""
    choices: tuple[Choice, ...] = ()
    typed: bool = False
    """Whether the agent also takes an answer in the person's own words."""
    id: str = ""
    """The showing's id, given by `Asked`; a harness reads a question without one."""


@dataclass(frozen=True)
class Found:
    """A question read off the screen, with the harness's keys that answer it."""

    question: Question
    keys: Callable[[int | None, str | None], Sequence[bytes]]
    """The keys for a choice's index or a typed text, sent one item at a time."""
    opening: bytes = b""
    """Keys that bring a question kept aside forward; the screen is read again after them."""
    closing: bytes = b""
    """Keys that put it aside again when what they brought forward is another question."""
    entered: Callable[[bytes], str | None] | None = None
    """The words in the question's own field, read off a whole screen that still shows this
    question with its field chosen; None for any other screen. A screen question takes the
    person's words only where its reader knows its field this way."""


class ChoiceInfo(ApiModel):
    label: str
    detail: str
    wider: bool
    """Allows more than this one action; never the highlighted choice."""


class AgentQuestion(ApiModel):
    """A question the agent waits on, as its harness read it, with the agent's choices."""

    id: str
    """This showing of the question; an answer names it."""
    asks: Asks
    title: str
    text: list[str]
    action: str
    """For a permission, what the agent wants to do."""
    choices: list[ChoiceInfo]
    typed: bool
    """Whether an answer in the person's own words is taken."""

    @classmethod
    def of(cls, question: Question) -> "AgentQuestion":
        return cls.model_validate(asdict(question))


class QuestionChangedError(Exception):
    """The question the answer named is no longer the one the agent asks."""


class WordsUnsentError(QuestionChangedError):
    """The person's words are typed into the agent's terminal, but the key that sends them
    was not pressed: the screen did not show them in the question's own field."""


@runtime_checkable
class AnsweringSession(Protocol):
    """A session whose harness answers the questions it publishes."""

    async def answer(self, question: str, choice: int | None, text: str | None) -> str:
        """Answer the shown question with one of its choices or with text, once.

        Returns the words of the answer sent. Raises `QuestionChangedError`, having sent
        nothing, when that question is no longer the one the agent asks.
        """
        ...


def wider(label: str) -> bool:
    words = label.lower().replace("\u2019", "'")
    return any(word in words for word in WIDER)


def choice(label: str, detail: str = "") -> Choice:
    return Choice(label, detail, wider(f"{label} {detail}"))


class Asked:
    """Gives each showing of a question its id, and keeps an answered one from showing
    again while the screen still draws it."""

    def __init__(self) -> None:
        self.shown: Question | None = None
        self._answered: Question | None = None

    def see(self, found: Question | None) -> bool:
        """Take what the agent asks now; whether the shown question changed."""
        if found is not None and same(found, self._answered):
            found = None
        else:
            self._answered = None
        if same(found, self.shown):
            return False
        self.shown = None if found is None else replace(found, id=uuid4().hex)
        return True

    def check(self, id: str, found: Question | None) -> Question:
        """The question to answer: the shown one, read again unchanged, or the error."""
        shown = self.shown
        self.see(found)
        if shown is None or shown.id != id or self.shown is None or self.shown.id != id:
            raise QuestionChangedError(CHANGED)
        return shown

    def answered(self) -> None:
        self._answered, self.shown = self.shown, None


def same(one: Question | None, other: Question | None) -> bool:
    """Whether two readings show the same question, whatever their ids."""
    if one is None or other is None:
        return one is other
    return replace(one, id="") == replace(other, id="")


def offered(found: Found | None) -> Question | None:
    """The question a screen shows, taking the person's words only where its reader reads
    them back off the question's field before the key that sends them."""
    if found is None or found.entered is not None or not found.question.typed:
        return None if found is None else found.question
    return replace(found.question, typed=False)


def label_of(question: Question, choice: int | None, text: str | None) -> str:
    """The words of an answer, or ValueError for one the question does not take."""
    if text is not None:
        if not question.typed or not text.strip() or choice is not None:
            raise ValueError("This question takes no typed answer.")
        return text.strip()
    if choice is None or not 0 <= choice < len(question.choices):
        raise ValueError("Choose one of the question's choices.")
    return question.choices[choice].label


def moves(cursor: int, row: int) -> bytes:
    """The arrow keys that walk a list's cursor to a row."""
    return (b"\x1b[B" if row > cursor else b"\x1b[A") * abs(row - cursor)

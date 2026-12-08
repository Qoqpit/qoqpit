"""The public API of an agent's questions: `kernel.sessions.answer`, and the notices
that say in the chat whether a question was answered from the chat or outside it."""

from dataclasses import dataclass, field

import anyio

from qoqpit.kernel.api.events import EventHub
from qoqpit.kernel.api.table import ApiModel, Namespace
from qoqpit.kernel.questions import (
    UNSENT,
    AgentQuestion,
    AnsweringSession,
    QuestionChangedError,
    WordsUnsentError,
)
from qoqpit.kernel.session_records import SessionInfo, refused
from qoqpit.kernel.sessions import CHANGED as SESSIONS_CHANGED
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.settings import Setting, Settings

CHANGED = "The question changed before the answer; nothing was sent."
ANSWERED = "The question was already answered; nothing was sent."
MOVED_ON = ("working", "idle", "waiting")
QUICK_ANSWERS = Setting(
    name="quickAnswers",
    value_type=bool,
    default=True,
    label="Quick answers",
    description="Offer answer buttons over the message field when the agent's last message "
    "ends with a simple question; a press sends the answer as a message.",
    order=3,
)


class Answer(ApiModel):
    id: str
    question: str
    """The id of the shown question."""
    choice: int | None = None
    """The index of one of its choices."""
    text: str | None = None
    """An answer in the person's own words, where the question takes one."""


class Answered(ApiModel):
    answer: str
    """The words of the answer sent."""


def subject(question: AgentQuestion) -> str:
    return f"{question.title}: {question.action}" if question.action else question.title


@dataclass
class Answers:
    sessions: Sessions
    shown: dict[str, AgentQuestion] = field(default_factory=dict)
    mine: set[str] = field(default_factory=set)
    """Questions answered from the chat."""
    unsent: set[str] = field(default_factory=set)
    """Questions whose person's words are typed in the terminal but not sent; never twice."""
    locks: dict[str, anyio.Lock] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.sessions.chats.holds.append(lambda id, _at, _kept: self.asks(id))

    async def answer(self, params: Answer) -> Answered:
        self.sessions.record(params.id)
        live = self.sessions.live.get(params.id)
        if live is None:
            raise refused("the session's agent is not running", id=params.id)
        if not isinstance(live.session, AnsweringSession):
            raise refused("This agent's questions are answered in its terminal.", id=params.id)
        async with self.locks.setdefault(params.id, anyio.Lock()):
            if params.question in self.mine:
                raise refused(ANSWERED, id=params.id)
            if params.question in self.unsent:
                raise refused(UNSENT, id=params.id)
            shown = self.sessions.info(params.id).question
            if shown is None or shown.id != params.question:
                raise refused(CHANGED, id=params.id, question=shown.id if shown else "")
            self.mine.add(params.question)
            try:
                words = await live.session.answer(params.question, params.choice, params.text)
            except BaseException as error:
                # Not answered: another press reads the screen again before any key.
                self.mine.discard(params.question)
                if isinstance(error, WordsUnsentError):
                    self.unsent.add(params.question)
                    raise refused(UNSENT, id=params.id) from error
                if isinstance(error, QuestionChangedError):
                    raise refused(CHANGED, id=params.id) from error
                if isinstance(error, ValueError):
                    raise refused(str(error), id=params.id) from error
                raise
        await self.sessions.chats.notice(
            params.id,
            f"Answered from the chat with “{words}”. {subject(shown)}",
            key=f"answer-{shown.id}",
        )
        return Answered(answer=words)

    def asks(self, id: str) -> bool:
        live = self.sessions.live.get(id)
        return live is not None and live.state.question is not None

    def changed(self, info: ApiModel) -> None:
        """Say in the chat that a shown question was answered or dismissed outside it once the
        agent moved on from it without an answer from the chat."""
        if not isinstance(info, SessionInfo):
            return
        before, now = self.shown.get(info.id), info.question
        if now is not None:
            self.shown[info.id] = now
        if before is None or (now is not None and now.id == before.id):
            return
        if now is None:
            if info.state == "waiting":
                return
            del self.shown[info.id]
        self.unsent.discard(before.id)
        if before.id in self.mine:
            self.mine.discard(before.id)
        elif info.state in MOVED_ON:
            self.sessions.tasks().start_soon(self._terminal, info.id, before)

    async def _terminal(self, id: str, question: AgentQuestion) -> None:
        text = f"Answered or dismissed outside the chat. {subject(question)}"
        await self.sessions.chats.notice(id, text, key=f"answer-{question.id}")


def declare(kernel: Namespace, sessions: Sessions, events: EventHub, settings: Settings) -> None:
    answers = Answers(sessions)
    events.listen(SESSIONS_CHANGED, answers.changed)
    settings.declare("kernel", QUICK_ANSWERS)

    @kernel.method("sessions.answer", finish_on_disconnect=True)
    async def answer(params: Answer) -> Answered:
        """Answer the question a session's agent waits on, from the chat.

        Name the shown question's id and one of its choices, or `text` where the question
        takes the person's own words. The harness reads the question again first and sends
        its keys once; a question that changed or went away, or one already answered, is
        refused and nothing is sent. Words the screen did not show in the question's own
        field before the key that sends them stay typed and unsent, for the terminal.
        """
        return await answers.answer(params)

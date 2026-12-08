"""Answer a question a harness reads off its agent's terminal screen."""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager

import anyio

from qoqpit.kernel.harness_logs import HarnessHistory
from qoqpit.kernel.places import Attachment, Place
from qoqpit.kernel.questions import CHANGED, QuestionChangedError, label_of, same

KEY_PAUSE = 0.1
OPEN_WAIT = 0.3


class ScreenQuestions:
    """Answers the questions its history reads off the session's terminal screen.

    The session holds its place, its terminal, the lock its typing takes, and a history
    made with the reader of its questions.
    """

    place: Place
    terminal: str
    typing: anyio.Lock
    history: HarnessHistory

    async def answer(self, question: str, choice: int | None, text: str | None) -> str:
        async with self.typing:
            return await answer_on_screen(
                self.history, lambda: self.place.attach(self.terminal), (question, choice, text)
            )


async def answer_on_screen(
    history: HarnessHistory,
    attach: Callable[[], AbstractAsyncContextManager[Attachment]],
    answer: tuple[str, int | None, str | None],
) -> str:
    """Read the screen again and send the answer's keys only to the question shown, once.

    The caller holds its typing lock, so that no message is typed meanwhile. A question
    kept aside is brought forward first and must then show the same question.
    """
    id, choice, text = answer
    read = history.questions
    if read is None:
        raise QuestionChangedError(CHANGED)
    async with attach() as terminal:
        found = read(await terminal.read())
        shown = history.check(id, found)
        words = label_of(shown, choice, text)
        if found is None:
            raise QuestionChangedError(CHANGED)
        if not found.opening:
            history.answered()
            await send(terminal, found.keys(choice, text))
            return words
        await terminal.send(found.opening)
    await anyio.sleep(OPEN_WAIT)
    async with attach() as terminal:
        again = read(await terminal.read())
        if again is None or again.opening or not same(again.question, shown):
            await terminal.send(found.closing)
            raise QuestionChangedError(CHANGED)
        history.answered()
        await send(terminal, again.keys(choice, text))
    return words


async def send(terminal: Attachment, keys: Sequence[bytes]) -> None:
    for key in keys:
        await terminal.send(key)
        await anyio.sleep(KEY_PAUSE)

"""Answer a question a harness reads off its agent's terminal screen."""

from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager

import anyio

from qoqpit.kernel.harness_logs import HarnessHistory
from qoqpit.kernel.places import Attachment, Place
from qoqpit.kernel.questions import (
    CHANGED,
    UNSENT,
    Found,
    Question,
    QuestionChangedError,
    WordsUnsentError,
    label_of,
    offered,
    same,
)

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
    kept aside is brought forward first and must then show the same question. Between
    one key and the next the screen must still show it, and before the key that sends
    the person's words, those words in its own field, so that no key confirms a question
    that took its place.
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
            await send(terminal, found.keys(choice, text), still(attach, read, shown, found, text))
            history.answered()
            return words
        await terminal.send(found.opening)
    await anyio.sleep(OPEN_WAIT)
    async with attach() as terminal:
        again = read(await terminal.read())
        if again is None or again.opening or not same(offered(again), shown):
            await terminal.send(found.closing)
            raise QuestionChangedError(CHANGED)
        await send(terminal, again.keys(choice, text), still(attach, read, shown, again, text))
        history.answered()
    return words


Still = Callable[[int, int], Awaitable[bool]]


def still(
    attach: Callable[[], AbstractAsyncContextManager[Attachment]],
    read: Callable[[bytes], Found | None],
    shown: Question,
    found: Found,
    text: str | None,
) -> Still:
    """Whether the screen, read whole in a view of its own, still shows `shown` before the
    key at `at` of `count`. Before the key that sends the person's words, the screen must
    show exactly those words in the question's field, as `found` reads it; otherwise the
    words stay typed and unsent."""

    async def showing(at: int, count: int) -> bool:
        if at == 0:
            return True
        async with attach() as view:
            screen = await view.read()
        if text is not None and at == count - 1:
            if found.entered is None or found.entered(screen) != " ".join(text.split()):
                raise WordsUnsentError(UNSENT)
            return True
        again = read(screen)
        return again is not None and not again.opening and same(offered(again), shown)

    return showing


async def send(terminal: Attachment, keys: Sequence[bytes], showing: Still) -> None:
    """Send the keys one at a time, and nothing more once the question is not shown."""
    for at, key in enumerate(keys):
        if not await showing(at, len(keys)):
            raise QuestionChangedError(CHANGED)
        await terminal.send(key)
        await anyio.sleep(KEY_PAUSE)

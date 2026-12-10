"""History and JSONL plumbing used by harness plugins."""

from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing
from datetime import UTC, datetime
from hashlib import blake2b

import anyio

from qoqpit.kernel.file_lines import FileLine, LineBuffer, PositionedFiles
from qoqpit.kernel.harnesses import Activity, AgentState, ConversationEvent, WaitingFor
from qoqpit.kernel.places import Place
from qoqpit.kernel.questions import Asked, Found, Question

ASKING = ("idle", "working", "waiting")
"""Activities a question the agent asks the person turns into waiting for an answer."""


class HarnessHistory:
    def __init__(self, questions: Callable[[bytes], Found | None] | None = None) -> None:
        self.questions = questions
        """Reads the question a terminal's screen shows, for a harness that answers them."""
        self.asked = Asked()
        self._asked_for: tuple[Activity, WaitingFor | None, str | None] = ("idle", None, None)
        self._states: list[AgentState] = []
        self._events: list[ConversationEvent] = []
        self._ids: dict[str, int] = {}
        self._changed = anyio.Event()

    @property
    def state(self) -> AgentState:
        return self._states[-1]

    def start(self, at: datetime) -> None:
        if not self._states:
            self.publish("idle", at)

    def publish(
        self,
        activity: Activity,
        at: datetime,
        waiting: WaitingFor | None = None,
        *,
        reason: str | None = None,
    ) -> None:
        """Publish the harness's state; a question it reads makes it waiting for that."""
        self._asked_for = (activity, waiting, reason)
        question = self.asked.shown if activity in ASKING else None
        if question is not None:
            activity, waiting = "waiting", question.asks
        previous = self._states[-1] if self._states else None
        if previous is None or (activity, waiting, reason, question) != (
            previous.activity,
            previous.waiting_for,
            previous.reason,
            previous.question,
        ):
            since = at if previous is None else max(at, previous.since)
            if previous is not None and (activity, waiting, reason) == (
                previous.activity,
                previous.waiting_for,
                previous.reason,
            ):
                since = previous.since
            self._states.append(
                AgentState(activity, since, waiting, reason=reason, question=question)
            )
        self.wake()

    def look(self, screen: bytes) -> None:
        """Take the question the screen shows now, and publish its change."""
        found = None if self.questions is None else self.questions(screen)
        if self.asked.see(None if found is None else found.question):
            self._ask_again()

    def check(self, id: str, found: Found | None) -> Question:
        """The shown question `id`, read again unchanged; a change it finds is published."""
        shown = self.asked.shown
        try:
            return self.asked.check(id, None if found is None else found.question)
        finally:
            if self.asked.shown is not shown:
                self._ask_again()

    def answered(self) -> None:
        self.asked.answered()
        self._ask_again()

    def _ask_again(self) -> None:
        if self._states:
            activity, waiting, reason = self._asked_for
            self.publish(activity, datetime.now(UTC), waiting, reason=reason)

    def add(self, event: ConversationEvent) -> bool:
        if event.id in self._ids:
            return False
        self._ids[event.id] = len(self._events)
        self._events.append(event)
        return True

    def snapshot(self) -> list[ConversationEvent]:
        return list(self._events)

    def wake(self) -> None:
        self._changed.set()
        self._changed = anyio.Event()

    async def wait(self) -> None:
        event = self._changed
        await event.wait()

    async def until(self, done: Callable[[], bool], seconds: float) -> None:
        with anyio.move_on_after(seconds):
            event = self._changed
            while not done():
                await event.wait()
                event = self._changed

    async def _items[T](
        self, items: list[T], at: int, done: Callable[[], bool]
    ) -> AsyncIterator[T]:
        while True:
            event = self._changed
            while at < len(items):
                yield items[at]
                at += 1
            if done():
                return
            await event.wait()

    def states(self, done: Callable[[], bool]) -> AsyncIterator[AgentState]:
        return self._items(self._states, len(self._states) - 1, done)

    def events(
        self, after: str | None, done: Callable[[], bool]
    ) -> AsyncIterator[ConversationEvent]:
        if after is not None and after not in self._ids:
            raise ValueError(f"there is no event {after} in this conversation")
        return self._items(self._events, 0 if after is None else self._ids[after] + 1, done)


class _FileProgress:
    def __init__(self) -> None:
        self.prefix: list[bytes] = []
        self.seen = 0

    def take(self, index: int, digest: bytes) -> int | None:
        # A new reader or a replaced file can replay the old prefix. Keep the ordinal
        # of every published line reserved, even when the file's next record starts at 0.
        if index < len(self.prefix):
            if digest == self.prefix[index]:
                return None
            del self.prefix[index:]
        self.prefix.append(digest)
        ordinal = self.seen
        self.seen += 1
        return ordinal


type TakeLine = Callable[[str, int, FileLine], None]


def _fingerprint(line: FileLine) -> bytes:
    return blake2b(line.data, digest_size=16).digest()


class JsonlReader:
    """Join the live tail and snapshots at complete record boundaries."""

    def __init__(self, place: Place) -> None:
        self.place = place
        self.files: dict[str, _FileProgress] = {}
        self._reading = anyio.Lock()

    async def follow(self, path: str, take: TakeLine) -> None:
        progress = self.files.setdefault(path, _FileProgress())
        index = 0
        async with aclosing(self._lines(path)) as lines:
            async for line in lines:
                if line.offset == 0:
                    index = 0
                if (ordinal := progress.take(index, _fingerprint(line))) is not None:
                    take(path, ordinal, line)
                index += 1

    async def _lines(self, path: str) -> AsyncGenerator[FileLine]:
        if isinstance(self.place, PositionedFiles):
            async with aclosing(self.place.follow_lines(path, from_start=True)) as lines:
                async for line in lines:
                    yield line
            return
        offset = 0
        async for data in self.place.follow(path, from_start=True):
            yield FileLine(data, offset)
            offset += len(data)

    async def drain(self, path: str, take: TakeLine) -> bool:
        progress = self.files.setdefault(path, _FileProgress())
        async with self._reading:
            seen = progress.seen
            try:
                data = await self.place.read_file(path)
            except FileNotFoundError:
                return False
            raced = seen != progress.seen
            for index, line in enumerate(LineBuffer().feed(0, data)):
                digest = _fingerprint(line)
                if raced and index < len(progress.prefix) and digest != progress.prefix[index]:
                    return False
                if (ordinal := progress.take(index, digest)) is not None:
                    take(path, ordinal, line)
        return True

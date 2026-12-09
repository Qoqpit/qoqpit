"""The fake harness's record of a session's states and events (fake_harness.py)."""

from collections.abc import AsyncIterator

import anyio


class Log[T]:
    """Items in order, read from any position and then followed as they come."""

    def __init__(self) -> None:
        self.items: list[T] = []
        self.closed = False
        self._changed: anyio.Event | None = None

    def add(self, item: T) -> None:
        self.items.append(item)
        self._wake()

    def close(self) -> None:
        self.closed = True
        self._wake()

    def _wake(self) -> None:
        if self._changed is not None:
            self._changed.set()
            self._changed = None

    async def follow(self, start: int) -> AsyncIterator[T]:
        index = start
        while True:
            while index < len(self.items):
                yield self.items[index]
                index += 1
            if self.closed:
                return
            if self._changed is None:
                self._changed = anyio.Event()
            await self._changed.wait()

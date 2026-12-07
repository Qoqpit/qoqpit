"""Order terminal API input with the harness's automatic submission."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from weakref import WeakValueDictionary

from qoqpit.kernel.places import InputUncertainError

TERMINAL_REPORTS = re.compile(rb"(?:\x1b\[[IO]|\x1b\[\?2026;[0-4]\$y)+")


class TerminalInputOrder:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.revision = 0
        self.interacted = False

    async def send(self, data: bytes, write: Callable[[], Awaitable[None]]) -> None:
        async with self.lock:
            try:
                await write()
            except InputUncertainError:
                self._written(data)
                raise
            else:
                self._written(data)

    def _written(self, data: bytes) -> None:
        if data:
            self.revision += 1
            # xterm reports focus and synchronized output even when nobody has typed.
            self.interacted = self.interacted or TERMINAL_REPORTS.fullmatch(data) is None


class TerminalInputOrders:
    def __init__(self) -> None:
        self._terminals: WeakValueDictionary[tuple[str, str], TerminalInputOrder] = (
            WeakValueDictionary()
        )

    def for_terminal(self, place: str, name: str) -> TerminalInputOrder:
        return self._terminals.setdefault((place, name), TerminalInputOrder())

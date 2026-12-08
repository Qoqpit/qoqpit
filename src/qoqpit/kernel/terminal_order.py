"""Order terminal API input with the harness's automatic submission."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from weakref import WeakValueDictionary

from qoqpit.kernel.places import InputUncertainError

COLOUR = rb"rgb:[0-9a-f]{1,4}/[0-9a-f]{1,4}/[0-9a-f]{1,4}(?:\x07|\x1b\\)"
TERMINAL_REPORTS = re.compile(
    rb"(?:\x1b\[[IO]|\x1b\[\??\d+;[0-4]\$y|\x1b\](?:1[0-2]|4;\d+);" + COLOUR + rb")+"
)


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
            # xterm reports focus, and the modes and colours a program asks it about, even
            # when nobody has typed.
            self.interacted = self.interacted or TERMINAL_REPORTS.fullmatch(data) is None


class TerminalInputOrders:
    def __init__(self) -> None:
        self._terminals: WeakValueDictionary[tuple[str, str], TerminalInputOrder] = (
            WeakValueDictionary()
        )

    def for_terminal(self, place: str, name: str) -> TerminalInputOrder:
        return self._terminals.setdefault((place, name), TerminalInputOrder())

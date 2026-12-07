"""Keys pressed in an agent's terminal one at a time, each screen read anew, for a harness
that drives the agent's own pickers as a person would."""

from collections.abc import Callable
from dataclasses import dataclass

import anyio

from qoqpit.kernel.input_confirmation import terminal_snapshot
from qoqpit.kernel.places import Place

UP, DOWN, RIGHT, LEFT = b"\x1b[A", b"\x1b[B", b"\x1b[C", b"\x1b[D"
ENTER, ESCAPE = b"\r", b"\x1b"


@dataclass(frozen=True)
class TerminalKeys:
    place: Place
    terminal: str
    timeout: float
    pause: float = 0.09
    poll: float = 0.1

    async def screen(self) -> bytes:
        return await terminal_snapshot(self.place, self.terminal, self.timeout)

    async def press(self, *keys: bytes) -> None:
        """Type each key and wait a moment after it, so a lone Escape is not read together
        with the key that follows it."""
        with anyio.fail_after(self.timeout + self.pause * len(keys)):
            async with self.place.attach(self.terminal) as client:
                for key in keys:
                    await client.send(key)
                    await anyio.sleep(self.pause)

    async def until[T](self, look: Callable[[bytes], T | None], seconds: float) -> T | None:
        """The first truthy answer of `look` on a screen read within `seconds`, else None."""
        with anyio.move_on_after(seconds):
            while True:
                if found := look(await self.screen()):
                    return found
                await anyio.sleep(self.poll)
        return None

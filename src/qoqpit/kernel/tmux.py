"""Screen, bytes and commands of a tmux control-mode attachment."""

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from qoqpit.kernel.places import InputUncertainError, PlaceError, TerminalNotFoundError

SEND = 256
COMMAND_WAIT = 3
BACKSLASH = ord("\\")


def unescape(data: bytes) -> bytes:
    """Undo control mode's escaping, a backslash and three octal digits."""
    out, i = bytearray(), 0
    while i < len(data):
        if data[i] == BACKSLASH and data[i + 1 : i + 4].isdigit():
            out.append(int(data[i + 1 : i + 4], 8))
            i += 4
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


class TmuxError(Exception):
    pass


@dataclass
class ControlBlock:
    header: bytes
    lines: list[bytes] = field(default_factory=list)


class TmuxAttachment:
    """A tmux control-mode client of one session: its output, and commands to it."""

    def __init__(
        self,
        readline: Callable[[], Awaitable[bytes]],
        send: Callable[[bytes], Awaitable[None]],
        target: str,
    ) -> None:
        self.readline, self.write = readline, send
        self.target = target
        self.screen: bytes | None = None
        self.ended = False
        self.reading, self.sending = asyncio.Lock(), asyncio.Lock()
        self.block: ControlBlock | None = None
        self.response: tuple[bytes, list[bytes]] | None = None
        self.output: deque[bytes] = deque()

    def _block_line(self, block: ControlBlock, line: bytes) -> None:
        marker, _, header = line.partition(b" ")
        if marker in (b"%end", b"%error") and header == block.header:
            if header.endswith(b" 1"):
                self.response = marker, block.lines
            self.block = None
        else:
            block.lines.append(line)

    async def _receive(self) -> None:
        """One reader handles command responses and preserves output for the screen."""
        raw = await self.readline()
        line = raw.rstrip(b"\n")
        if not raw:
            self.ended = True
        elif self.block is not None:
            self._block_line(self.block, line)
        elif line.startswith(b"%exit"):
            self.ended = True
        elif line.startswith(b"%begin "):
            self.block = ControlBlock(line.removeprefix(b"%begin "))
        elif line.startswith(b"%output ") and (data := unescape(line.split(b" ", 2)[2])):
            self.output.append(data)

    async def _command(self, command: str) -> list[bytes]:
        if self.ended:
            raise TerminalNotFoundError(self.target)
        self.response = None
        try:
            async with asyncio.timeout(COMMAND_WAIT):
                await self.write(command.encode() + b"\n")
                while self.response is None and not self.ended:
                    async with self.reading:
                        if self.response is None and not self.ended:
                            await self._receive()
        except BaseException:
            # A later reply cannot be assigned to another command after this one was interrupted.
            self.ended = True
            raise
        if self.response is None:
            raise TerminalNotFoundError(self.target)
        marker, lines = self.response
        if marker == b"%error":
            raise TmuxError(b"\n".join(lines).decode(errors="replace"))
        return lines

    async def begin(self) -> None:
        content = await self._command(f"capture-pane -p -e -t {self.target}")
        cursor = await self._command(
            f"display-message -p -t {self.target} '#{{cursor_x}} #{{cursor_y}}'"
        )
        x, y = (int(number) for number in cursor[0].split())
        self.screen = b"\x1b[H\x1b[2J" + b"\r\n".join(content) + f"\x1b[{y + 1};{x + 1}H".encode()
        self.output.clear()

    async def read(self) -> bytes:
        if self.screen is not None:
            screen, self.screen = self.screen, None
            return screen
        while not self.output and not self.ended:
            async with self.reading:
                if not self.output and not self.ended:
                    await self._receive()
        return self.output.popleft() if self.output else b""

    async def send(self, data: bytes) -> None:
        async with self.sending:
            if self.ended:
                raise TerminalNotFoundError(self.target)
            try:
                for start in range(0, len(data), SEND):
                    keys = " ".join(f"{byte:02x}" for byte in data[start : start + SEND])
                    await self._command(f"send-keys -t {self.target} -H {keys}")
            except (OSError, PlaceError, TmuxError) as failure:
                raise InputUncertainError("tmux did not confirm the input") from failure

    async def resize(self, width: int, height: int) -> None:
        async with self.sending:
            await self._command(f"resize-window -t {self.target} -x {width} -y {height}")

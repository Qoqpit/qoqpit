"""Screen, bytes and commands of a tmux control-mode attachment."""

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from qoqpit.kernel.places import (
    InputUncertainError,
    PlaceError,
    TerminalNotFoundError,
    TerminalRepaint,
    TerminalScreen,
)

SEND = 256
COMMAND_WAIT = 3
BACKSLASH = ord("\\")
PANE_DEAD_SUBSCRIPTION = "qoqpit-pane-dead"
PANE_DEAD_NOTICE = f"%subscription-changed {PANE_DEAD_SUBSCRIPTION} ".encode()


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
        self.pane = b""
        self.pane_dead = False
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
        elif line.startswith(PANE_DEAD_NOTICE) and line.endswith(b" " + self.pane + b" : 1"):
            self.pane_dead = True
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

    async def _capture(self, target: str) -> tuple[bytes, bytes]:
        content = await self._command(f"capture-pane -p -e -t {target}")
        cursor = await self._command(
            f"display-message -p -t {target} '#{{cursor_x}} #{{cursor_y}} #{{pane_id}}'"
        )
        column, row, pane = cursor[0].split()
        x, y = int(column), int(row)
        screen = b"\x1b[H\x1b[2J" + b"\r\n".join(content) + f"\x1b[{y + 1};{x + 1}H".encode()
        return screen, pane

    async def begin(self) -> None:
        screen, self.pane = await self._capture(self.target)
        self.screen = TerminalScreen(screen)
        self.output.clear()
        # A single-pane subscription stops reporting that pane when its PTY closes.
        await self._command(f"refresh-client -B '{PANE_DEAD_SUBSCRIPTION}:%*:#{{pane_dead}}'")

    async def _finish_pane(self) -> None:
        async with self.sending:
            if self.ended:
                return
            try:
                screen, _ = await self._capture(self.pane.decode())
            except (TerminalNotFoundError, TmuxError, TimeoutError):
                pass
            else:
                # tmux can omit queued control output after the pane's PTY closes.
                self.output.append(TerminalRepaint(b"\x1b[?6l\x1b[r\x1b[0m" + screen))
            finally:
                self.ended = True

    async def read(self) -> bytes:
        if self.screen is not None:
            screen, self.screen = self.screen, None
            return screen
        while not (self.output or self.ended or self.pane_dead):
            async with self.reading:
                if not (self.output or self.ended or self.pane_dead):
                    await self._receive()
        if not self.output and self.pane_dead and not self.ended:
            await self._finish_pane()
        return self.output.popleft() if self.output else b""

    async def read_joined(self) -> bytes:
        async with self.sending:
            if self.pane_dead:
                raise TerminalNotFoundError(self.target)
            try:
                lines = await self._command(f"capture-pane -p -e -J -t {self.target}")
            except (OSError, TmuxError) as failure:
                raise PlaceError("tmux did not provide a joined screen") from failure
            return b"\n".join(lines)

    async def send(self, data: bytes) -> None:
        async with self.sending:
            if self.ended or self.pane_dead:
                raise TerminalNotFoundError(self.target)
            try:
                for start in range(0, len(data), SEND):
                    keys = " ".join(f"{byte:02x}" for byte in data[start : start + SEND])
                    await self._command(f"send-keys -t {self.target} -H {keys}")
            except (OSError, PlaceError, TmuxError) as failure:
                raise InputUncertainError("tmux did not confirm the input") from failure

    async def resize(self, width: int, height: int) -> None:
        async with self.sending:
            if self.pane_dead:
                raise TerminalNotFoundError(self.target)
            await self._command(f"resize-window -t {self.target} -x {width} -y {height}")

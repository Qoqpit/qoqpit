"""Screen, bytes and commands of a tmux control-mode attachment."""

from collections.abc import Awaitable, Callable

from qoqpit.kernel.places import TerminalNotFoundError

SEND = 256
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

    async def _line(self) -> bytes:
        line = await self.readline()
        if not line or line.startswith(b"%exit"):
            self.ended = True
        return line.rstrip(b"\n")

    async def _block(self) -> list[bytes]:
        """Skip to the answer of this client's next command and return its lines."""
        while not self.ended:
            line = await self._line()
            if line.startswith(b"%begin") and line.endswith(b" 1"):
                lines = []
                while not self.ended and not line.startswith((b"%end", b"%error")):
                    line = await self._line()
                    lines.append(line)
                if line.startswith(b"%error"):
                    raise TmuxError(b"\n".join(lines[:-1]).decode(errors="replace"))
                return lines[:-1]
        raise TerminalNotFoundError(self.target)

    async def _command(self, command: str) -> None:
        await self.write(command.encode() + b"\n")

    async def begin(self) -> None:
        await self._command(f"capture-pane -p -e -t {self.target}")
        await self._command(f"display-message -p -t {self.target} '#{{cursor_x}} #{{cursor_y}}'")
        content = await self._block()
        x, y = (int(number) for number in (await self._block())[0].split())
        self.screen = b"\x1b[H\x1b[2J" + b"\r\n".join(content) + f"\x1b[{y + 1};{x + 1}H".encode()

    async def read(self) -> bytes:
        if self.screen is not None:
            screen, self.screen = self.screen, None
            return screen
        while not self.ended:
            line = await self._line()
            if line.startswith(b"%output "):
                data = unescape(line.split(b" ", 2)[2])
                if data:
                    return data
            elif line.startswith(b"%begin"):
                while not self.ended and not line.startswith((b"%end", b"%error")):
                    line = await self._line()
        return b""

    async def send(self, data: bytes) -> None:
        for start in range(0, len(data), SEND):
            keys = " ".join(f"{byte:02x}" for byte in data[start : start + SEND])
            await self._command(f"send-keys -t {self.target} -H {keys}")

    async def resize(self, width: int, height: int) -> None:
        await self._command(f"resize-window -t {self.target} -x {width} -y {height}")

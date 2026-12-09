"""Reconstruct the normal and alternate buffers of a tmux pane."""

from dataclasses import dataclass
from typing import Self

from qoqpit.kernel.places import TerminalScreen

HISTORY_LINES = 500
MODE_SEQUENCES = {
    "keypad_cursor_flag": b"\x1b[?1h",
    "keypad_flag": b"\x1b=",
    "insert_flag": b"\x1b[4h",
    "mouse_standard_flag": b"\x1b[?1000h",
    "mouse_button_flag": b"\x1b[?1002h",
    "mouse_all_flag": b"\x1b[?1003h",
    "mouse_sgr_flag": b"\x1b[?1006h",
}
FIELDS = (
    "pane_id",
    "window_id",
    "pane_width",
    "pane_height",
    "cursor_x",
    "cursor_y",
    "history_size",
    "alternate_saved_x",
    "alternate_saved_y",
    "scroll_region_upper",
    "scroll_region_lower",
    "alternate_on",
    "wrap_flag",
    "origin_flag",
    "cursor_flag",
    *MODE_SEQUENCES,
)
SCREEN_FORMAT = "|".join(f"#{{{field}}}" for field in FIELDS)


def position(x: int, y: int) -> bytes:
    return f"\x1b[{y + 1};{x + 1}H".encode()


def paint(lines: list[bytes]) -> bytes:
    return b"\x1b[H\x1b[2J" + b"\r\n".join(lines)


@dataclass(frozen=True)
class PaneState:
    pane: bytes
    window: bytes
    width: int
    height: int
    x: int
    y: int
    saved_x: int
    saved_y: int
    top: int
    bottom: int
    has_history: bool
    modes: frozenset[str]

    @classmethod
    def parse(cls, line: bytes) -> "PaneState":
        fields = dict(zip(FIELDS, line.split(b"|"), strict=True))

        def number(key: str) -> int:
            return int(fields[key] or b"0")

        width, height = number("pane_width"), number("pane_height")
        return cls(
            pane=fields["pane_id"],
            window=fields["window_id"],
            width=width,
            height=height,
            x=min(number("cursor_x"), width - 1),
            y=min(number("cursor_y"), height - 1),
            saved_x=min(number("alternate_saved_x"), width - 1),
            saved_y=min(number("alternate_saved_y"), height - 1),
            top=number("scroll_region_upper"),
            bottom=number("scroll_region_lower"),
            has_history=number("history_size") > 0,
            modes=frozenset(key for key, value in fields.items() if value == b"1"),
        )

    def restore(self) -> bytes:
        origin = "origin_flag" in self.modes
        region = f"\x1b[{self.top + 1};{self.bottom + 1}r".encode()
        cursor = position(self.x, self.y - self.top if origin else self.y)
        modes = b"".join(mode for flag, mode in MODE_SEQUENCES.items() if flag in self.modes)
        return b"".join(
            (
                region,
                b"\x1b[?6h" if origin else b"",
                cursor,
                b"\x1b[?7h" if "wrap_flag" in self.modes else b"",
                b"\x1b[?25l" if "cursor_flag" not in self.modes else b"",
                modes,
            )
        )


class TmuxScreen(TerminalScreen):
    """The visible screen for a harness, with the pane capture for a viewer."""

    state: PaneState
    history: list[bytes]
    visible: list[bytes]
    saved: list[bytes]
    pending: bytes

    def __new__(
        cls, capture: list[bytes], saved: list[bytes], state: PaneState, pending: bytes
    ) -> Self:
        history, visible = capture[: -state.height], capture[-state.height :]
        screen = super().__new__(cls, paint(visible) + position(state.x, state.y))
        screen.state, screen.history, screen.visible = state, history, visible
        screen.saved, screen.pending = saved, pending
        return screen

    def replay(self, limit: int) -> bytes:
        state = self.state
        normal = self.visible
        alternate = b""
        if "alternate_on" in state.modes:
            normal = self.saved + [b""] * max(0, state.height - len(self.saved))
            alternate = (
                position(state.saved_x, state.saved_y) + b"\x1b[?1049h\x1b[0m" + paint(self.visible)
            )

        start = b"\x1b[?7l\x1b[H\x1b[2J"
        current = b"\x1b[0m" + b"\r\n".join(normal) + alternate + state.restore() + self.pending
        remaining = limit - len(start) - len(current)
        history = []
        for line in reversed(self.history):
            remaining -= len(line) + 2
            if remaining < 0:
                break
            history.append(line + b"\r\n")
        return start + b"".join(reversed(history)) + current

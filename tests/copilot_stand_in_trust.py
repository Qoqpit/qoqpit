"""The Copilot stand-in's question whether to trust the folder it starts in, drawn as Copilot
1.0.122 draws it: a box over the terminal's whole width at the bottom of the screen, its text
wrapped to that width, and, while it is taller than the terminal, only as many of its rows as
fit up to the selected choice, with a footer that says it scrolls.

Copilot asks in a folder its `config.json` does not list in `trustedFolders`; the stand-in asks
only once that list exists. `1. Yes` trusts the folder for this session and writes nothing,
`2. Yes, and remember this folder for future sessions` adds it to `trustedFolders`, and
`3. No (Esc)` ends the program. Every key the question is given is kept in
`fixture-trust-keys`, and `fixture-trust-screen` names a variant: `other` words it otherwise.
With `fixture-trust-reports`, the question is drawn only once the terminal has answered, with
those bytes, what Copilot asks it as it starts, and `fixture-trust-asking` shows it waits."""

import json
import os
import textwrap
from pathlib import Path

GRAY, PLAIN, BOLD, RESET = "\x1b[90m", "\x1b[39m", "\x1b[1m", "\x1b[0m"
SELECTED, UNSELECTED = "\x1b[97m\x1b[44m", "\x1b[49m"
TABS = " [Current]  Sessions   Issues   Pull requests   Gists"
HEADING = "Confirm folder trust"
BODY = (
    "Copilot can read files in this folder and, with your permission, edit them or run code "
    "and shell commands. It will remember your permissions for the rest of this session."
)
GIT = (
    "Git commands run in this folder may use configuration from the enclosing repository and "
    "execute programs configured by that repository."
)
PARAGRAPHS = (BODY, GIT, "Do you trust the files in this folder?")
OTHER = "Copilot can read every file on this computer."
CHOICES = ("1. Yes", "2. Yes, and remember this folder for future sessions", "3. No (Esc)")
FOOTER = "↑/↓ to navigate · enter to select · esc to cancel"
SCROLLING = "↑/↓ to navigate · pgup/pgdn to scroll · enter to select · esc to cancel"
UP, DOWN, ENTER, ESCAPE = b"\x1b[A", b"\x1b[B", b"\r", b"\x1b"


def home() -> Path:
    return Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")


def config() -> dict[str, object]:
    path = home() / "config.json"
    if not path.is_file():
        return {}
    text = "\n".join(line for line in path.read_text().splitlines() if not line.startswith("//"))
    found: dict[str, object] = json.loads(text)
    return found


def asks(folder: str) -> bool:
    trusted = config().get("trustedFolders")
    return isinstance(trusted, list) and folder not in trusted


def wrapped(text: str, width: int) -> list[str]:
    return textwrap.wrap(text, width, break_on_hyphens=False) or [""]


def visible(row: str) -> int:
    for code in (GRAY, PLAIN, BOLD, RESET, SELECTED, UNSELECTED):
        row = row.replace(code, "")
    return len(row)


def side(text: str, inside: int) -> str:
    return f"{GRAY}│{PLAIN} {text}{' ' * (inside - visible(text))} {GRAY}│"


def screen(folder: str, chosen: int, columns: int, lines: int) -> str:
    inside = columns - 4
    paragraphs = PARAGRAPHS
    if (home() / "fixture-trust-screen").is_file():
        paragraphs = (OTHER, *PARAGRAPHS[1:])
    path = wrapped(folder, inside - 4)
    rows = [
        f"{GRAY}╭{'─' * (inside - 2)}╮",
        *(f"{GRAY}│{PLAIN} {row.ljust(inside - 4)} {GRAY}│" for row in path),
        f"{GRAY}╰{'─' * (inside - 2)}╯",
    ]
    for paragraph in paragraphs:
        rows += ["", *wrapped(paragraph, inside)]
    rows.append("")
    picked = 0
    for at, choice in enumerate(CHOICES):
        first, *rest = wrapped(choice, inside - 2)
        if at == chosen:
            picked = len(rows)
            pad = " " * (inside - 2 - len(first))
            rows.append(f"{SELECTED}\u276f {first}{PLAIN}{pad}{UNSELECTED}")
        else:
            rows.append(f"  {first}")
        rows += [f"  {row}" for row in rest]
    footer = wrapped(FOOTER, inside)
    room = lines - 3 - 5
    if len(rows) > room - len(footer):
        footer = wrapped(SCROLLING, inside)
        shown = room - len(footer)
        start = max(0, picked - shown + 1)
        rows = rows[start : start + shown]
    body = [
        f"{GRAY}╭{'─' * (columns - 2)}╮",
        side(f"{BOLD}{HEADING}{RESET}", inside),
        side(f"{GRAY}{'─' * inside}", inside),
        *(side(row, inside) for row in rows),
        side("", inside),
        *(side(row, inside) for row in footer),
        f"{GRAY}╰{'─' * (columns - 2)}╯{PLAIN}",
    ]
    return "\x1b[2J\x1b[H" + "\r\n".join([TABS, *[""] * (lines - 1 - len(body)), *body])


class TrustQuestion:
    """The question while it shows: the keys it takes, and whether the folder is trusted."""

    def __init__(self, folder: str) -> None:
        self.folder = folder
        self.chosen = 0
        self.keys = home() / "fixture-trust-keys"

    def reported(self) -> None:
        """Wait for the terminal's answers to Copilot's questions about its modes and colours,
        which reach the question as input, as they do before Copilot draws it."""
        reports = home() / "fixture-trust-reports"
        if not reports.is_file():
            return
        expected, taken = reports.read_bytes(), b""
        (home() / "fixture-trust-asking").touch()
        while len(taken) < len(expected) and (chunk := os.read(0, 4096)):
            taken += chunk
        with self.keys.open("ab") as keys:
            keys.write(taken)

    def draw(self) -> str:
        size = os.get_terminal_size(0)
        return screen(self.folder, self.chosen, size.columns, size.lines)

    def take(self, chunk: bytes) -> bool | None:
        """Take a key: True once the folder is trusted, False once refused, else None."""
        with self.keys.open("ab") as keys:
            keys.write(chunk)
        if chunk in (UP, DOWN):
            step = 1 if chunk == DOWN else -1
            self.chosen = min(max(self.chosen + step, 0), len(CHOICES) - 1)
        elif chunk == ESCAPE or (chunk == ENTER and self.chosen == len(CHOICES) - 1):
            return False
        elif chunk == ENTER:
            if self.chosen == 1:
                self.remember()
            return True
        return None

    def remember(self) -> None:
        settings = config()
        trusted = settings.get("trustedFolders")
        settings["trustedFolders"] = [*(trusted if isinstance(trusted, list) else []), self.folder]
        path = home() / "config.json"
        path.write_text("// This file is managed automatically.\n" + json.dumps(settings, indent=2))

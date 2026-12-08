"""Copilot's native question whether to trust the folder it starts in, which a consented launch
answers once with the choice that trusts the folder for this session only."""

import re
from pathlib import Path

from qoqpit.plugin_api import WorkspaceDialog

SCOPE = Path(__file__).with_name("workspace_scope.py").read_text(encoding="utf-8")
REVIEW = "Review folder trust in the Copilot terminal."
REASONS = {
    "scope": "Copilot may trust a wider folder. " + REVIEW,
    "unknown": "The folder or its configuration could not be verified. " + REVIEW,
}
HEADING = "Confirm folder trust"
POINTER = "\u276f "
BODY = (
    "Copilot can read files in this folder and, with your permission, edit them or run code "
    "and shell commands. It will remember your permissions for the rest of this session."
)
GIT = (
    "Git commands run in this folder may use configuration from the enclosing repository and "
    "execute programs configured by that repository."
)
PARAGRAPHS = (BODY, GIT, "Do you trust the files in this folder?")
CHOICES = ("1. Yes", "2. Yes, and remember this folder for future sessions", "3. No (Esc)")
FOOTER = "↑/↓ to navigate · enter to select · esc to cancel"
SCROLLING = "↑/↓ to navigate · pgup/pgdn to scroll · enter to select · esc to cancel"
CHOICE = re.compile(r"(?:\u276f )?\d\. ")


def inner(line: str) -> str | None:
    """A row's text inside the box's sides."""
    if len(line) > 1 and line[0] == line[-1] == "│":
        return line[1:-1].strip()
    return None


def box(lines: list[str]) -> list[str] | None:
    """The rows inside the question's box, which takes the screen's last lines."""
    if not lines or not (lines[-1].startswith("╰") and lines[-1].endswith("╯")):
        return None
    tops = [
        at
        for at, line in enumerate(lines[:-2])
        if line.startswith("╭") and line.endswith("╮") and inner(lines[at + 1]) == HEADING
    ]
    rows = [inner(line) for line in lines[tops[-1] + 1 : -1]] if tops else [None]
    return None if None in rows else [row for row in rows if row is not None]


def paragraphs(rows: list[str]) -> list[list[str]]:
    parts: list[list[str]] = [[]]
    for row in rows:
        if row:
            parts[-1].append(row)
        elif parts[-1]:
            parts.append([])
    return [part for part in parts if part]


def choices(rows: list[str]) -> list[str]:
    """The choices shown, each with its wrapped rows joined."""
    shown: list[str] = []
    for row in rows:
        if CHOICE.match(row) or not shown:
            shown.append(row)
        else:
            shown[-1] += " " + row
    return shown


def names(folder: str, rows: list[str], width: int) -> bool:
    """Whether the rows show the folder as Copilot wraps a path: at a space, which it leaves
    out, or inside a part longer than the row, after a full row."""
    if len(rows) == 1:
        return rows[0] == folder
    first, *rest = rows
    if not folder.startswith(first):
        return False
    after = folder.removeprefix(first)
    spaced = after.startswith(" ") and names(after.removeprefix(" "), rest, width)
    return spaced or (len(first) == width and names(after, rest, width))


def below(rest: list[str], folder: str, width: int) -> list[str] | None:
    """The rows under the folder's box, when the box shows the whole folder."""
    ends = [at for at, row in enumerate(rest) if row[:1] + row[-1:] == "╰╯"]
    if not ends or ends[0] == 0 or rest[ends[0] + 1 : ends[0] + 2] != [""]:
        return None
    path = [inner(row) for row in rest[: ends[0]]]
    if None in path or not names(folder, [row or "" for row in path], width):
        return None
    return rest[ends[0] + 2 :]


def complete(rows: list[str]) -> list[str] | None:
    """The choices shown, when every paragraph is whole and the choices and footer are as
    Copilot draws them: all three, or as many as fit while it says that it scrolls."""
    parts = paragraphs(rows)
    if len(parts) != len(PARAGRAPHS) + 2:
        return None
    *body, picks, footer = parts
    shown = choices(picks)
    plain = [choice.removeprefix(POINTER) for choice in shown]
    ending = " ".join(footer)
    whole = [" ".join(part) for part in body] == list(PARAGRAPHS)
    known = bool(plain) and plain == list(CHOICES[: len(plain)])
    fits = ending == SCROLLING or (ending == FOOTER and len(plain) == len(CHOICES))
    return shown if whole and known and fits else None


def selection(lines: list[str], folder: str, root: str) -> bool | None:
    """Only recognize the complete question about the verified folder: its heading, the folder,
    every paragraph and `1. Yes` in full, with the choices that follow as far as Copilot shows
    them while the question is taller than the terminal and says that it scrolls."""
    rows = box(lines)
    if rows is None or root != folder:
        return None
    match rows:
        case [_, rule, top, *rest] if set(rule) == {"─"} and top[:1] + top[-1:] == "╭╮":
            after = below(rest, folder, len(top) - 4)
            shown = None if after is None else complete(after)
            pointed = [at for at, choice in enumerate(shown or []) if choice.startswith(POINTER)]
            if len(pointed) == 1:
                return pointed == [0]
    return None


def asked(lines: list[str]) -> bool:
    return any(inner(line) == HEADING for line in lines)


DIALOG = WorkspaceDialog(asked, selection, SCOPE, REASONS, REVIEW)

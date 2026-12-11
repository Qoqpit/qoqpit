"""Read the question Claude Code draws on its whole screen, with its keys to answer it.

The question is the last part of the screen: below the last full-width rule, a title,
for a permission the command between two dashed rules, a numbered list with the cursor
mark on one row and the hint `… Esc to cancel` at the foot. A number picks its row at once;
`Type something` takes the person's words on its row: with the cursor there the hint says
`Enter to submit`, and the words typed take the row's place, wrapped under it (checked on
Claude Code 2.1.339).
"""

import re
from collections.abc import Callable, Sequence
from typing import Literal, Protocol

from qoqpit.plugin_api import Choice, Found, Question, WaitingFor, choice, moves

CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
RULE = re.compile(r"─{10,}")
DASHED = re.compile(r"╌{10,}")
ROW = re.compile(r"(\s*)(\u276f\s+)?(\d+)\.\s+(\S.*)")
HINT = re.compile(r".*\besc to cancel$", re.IGNORECASE)
TYPED = re.compile(r"Type something\b.*")
FIELD = re.compile(r".*\benter to submit\b.*", re.IGNORECASE)
"""The hint while the cursor is on the row of the person's words."""
FORM = ("☐", "☒", "✔", "[ ]", "[x]", "[✔]")
"""Marks of the question tool's several questions or several choices, left to the terminal."""
FEWEST = 2
"""The fewest choices a question offers."""
Asks = Literal["question", "permission"]


class Asking(Protocol):
    """A session whose hooks say whether its agent waits on a question, and of what kind."""

    @property
    def asking(self) -> bool: ...

    @property
    def base(self) -> tuple[object, WaitingFor | None]: ...


def reader(session: Asking) -> Callable[[bytes], Found | None]:
    """Reads the question the session's hooks report waiting on, as the whole screen shows it."""
    return lambda screen: (
        question_of(screen, "permission" if session.base[1] == "permission" else "question")
        if session.asking
        else None
    )


def plain_lines(screen: bytes) -> list[str]:
    lines = [CODES.sub(b"", line).decode(errors="replace").rstrip() for line in screen.split(b"\n")]
    lines = [line.replace("\r", "") for line in lines]
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def question_of(screen: bytes, asks: Asks) -> Found | None:
    read = reading(screen, asks)
    if read is None:
        return None
    question, labels, cursor, typed = read
    numbers = [at for at in range(len(labels)) if at != typed]

    def keys(picked: int | None, text: str | None) -> Sequence[bytes]:
        if text is not None and typed is not None:
            return [moves(cursor, typed), " ".join(text.split()).encode(), b"\r"]
        return [] if picked is None else [str(numbers[picked] + 1).encode()]

    def entered(again: bytes) -> str | None:
        shown = reading(again, asks)
        if shown is None or shown[0] != question or shown[3] is None or shown[2] != shown[3]:
            return None
        if not FIELD.fullmatch(plain_lines(again)[-1].strip()):
            return None
        row = shown[1][shown[3]]
        return "" if TYPED.fullmatch(row.label) else f"{row.label} {row.detail}".strip()

    return Found(question, keys, entered=entered if typed is not None else None)


def reading(screen: bytes, asks: Asks) -> tuple[Question, list[Choice], int, int | None] | None:
    """The question, its rows, the cursor's row and the row of the person's words."""
    lines = plain_lines(screen)
    rules = [at for at, line in enumerate(lines) if RULE.fullmatch(line.strip())]
    if not rules or not lines or not HINT.fullmatch(lines[-1].strip()):
        return None
    part = lines[rules[-1] + 1 : -1]
    while part and not part[-1].strip():
        part.pop()
    first = next((at for at, line in enumerate(part) if ROW.fullmatch(line)), None)
    if first is None:
        return None
    rows = rows_of(part[first:], permission=asks == "permission")
    head = [line.strip() for line in part[:first] if line.strip()]
    if rows is None or not head or any(mark in line for line in head for mark in FORM):
        return None
    labels, cursor = rows
    dashed = [at for at, line in enumerate(head) if DASHED.fullmatch(line)]
    action = ""
    match dashed:
        case [above, below]:
            action = "\n".join(head[above + 1 : below])
            head = head[:above] + head[below + 1 :]
        case [_, *_]:
            return None
    typed = next((at for at, row in enumerate(labels) if TYPED.fullmatch(row.label)), None)
    if typed is None and asks == "question" and FIELD.fullmatch(lines[-1].strip()):
        typed = cursor if cursor == len(labels) - 1 else None
    choices = tuple(row for at, row in enumerate(labels) if at != typed)
    if any(row.label.startswith(FORM) for row in choices):
        return None
    question = Question(asks, head[0], tuple(head[1:]), action, choices, typed is not None)
    return question, labels, cursor, typed


def rows_of(part: list[str], *, permission: bool) -> tuple[list[Choice], int] | None:
    """The numbered rows, each with the deeper lines under it, and the cursor's row."""
    rows: list[tuple[str, list[str]]] = []
    cursor: list[int] = []
    indent = 0
    for line in part:
        match = ROW.fullmatch(line)
        if match is not None and int(match[3]) == len(rows) + 1:
            if match[2]:
                cursor.append(len(rows))
            rows.append((match[4].strip(), []))
            indent = len(match[1]) + len(match[2] or "")
        elif rows and line.strip() and len(line) - len(line.lstrip()) > indent:
            rows[-1][1].append(line.strip())
        else:
            return None
    if len(rows) < FEWEST or len(cursor) != 1:
        return None
    if permission:
        return [choice(" ".join([label, *more])) for label, more in rows], cursor[0]
    return [choice(label, " ".join(more)) for label, more in rows], cursor[0]

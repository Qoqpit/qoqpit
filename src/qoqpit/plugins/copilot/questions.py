"""Read the question Copilot asks, with its keys to answer it.

`ask_user` asks the agent's own words, as its log records them, in a form between the
last two rules: `Copilot needs information.`, the message, the field's title, its
choices with the cursor mark on one and `Other (type your answer)` for the person's words,
and `… enter accept … esc cancel` (checked on Copilot 1.0.121). With the cursor on `Other`
a field of its own follows between two rules, the cursor mark and the words typed, wrapped,
or `Type your answer...` while empty (checked on Copilot 1.0.118). A permission is the box
that ends the screen, its numbered choices with the cursor mark on one and `… esc to cancel` below,
while the log has exactly one permission request; a number picks its row.
"""

import json
import re
from collections.abc import Collection, Sequence
from contextlib import suppress
from typing import Any

from qoqpit.plugin_api import ConversationEvent, Found, Question, choice, moves

CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
FORM = "Copilot needs information."
FORM_HINT = re.compile(r".*\benter accept\b.*\besc cancel$")
OTHER = re.compile(r"Other \(type your answer(?: below)?\)")
ROW = re.compile(r"(\u276f\s+)?(\d+)\.\s+(\S.*)")
START_PERMISSION = "confirm folder trust"
ENTER = b"\r"
FEWEST = 2
"""The fewest choices a question offers."""
CURSOR, DEFAULT = "\u276f", "\u2713"
EMPTY = "Type your answer..."


def plain_lines(screen: bytes) -> list[str]:
    raw = screen.replace(b"\r", b"").split(b"\n")
    lines = [CODES.sub(b"", line).decode(errors="replace").rstrip() for line in raw]
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def question_of(
    screen: bytes,
    events: Sequence[ConversationEvent],
    questions: Collection[str],
    permissions: Collection[str],
) -> Found | None:
    lines = plain_lines(screen)
    if len(permissions) == 1 and not questions:
        return permission(lines)
    asked = [event for event in events if event.kind == "tool-call" and event.call in questions]
    if len(asked) == 1 and asked[0].tool == "ask_user" and not permissions:
        return form(lines, asked[0].text)
    return None


def fields(text: str) -> tuple[str, str, tuple[str, ...]] | None:
    """The message, the field's title and its choices, for a form of one choice field."""
    with suppress(ValueError, TypeError, AttributeError, KeyError):
        arguments: dict[str, Any] = json.loads(text)
        message = arguments["message"]
        (field,) = arguments["requestedSchema"]["properties"].values()
        options = field["enum"]
        words = all(isinstance(option, str) for option in options)
        if isinstance(message, str) and len(options) >= FEWEST and words:
            return message, str(field.get("title") or ""), tuple(options)
    return None


def form(lines: list[str], text: str) -> Found | None:
    if (asked := fields(text)) is None:
        return None
    message, title, options = asked
    read = form_of(lines, message, title, options)
    if read is None:
        return None
    question, cursor = read

    def keys(picked: int | None, typed: str | None) -> Sequence[bytes]:
        if typed is not None:
            return [moves(cursor, len(options)), " ".join(typed.split()).encode(), ENTER]
        return [] if picked is None else [moves(cursor, picked), ENTER]

    def entered(again: bytes) -> str | None:
        shown = plain_lines(again)
        words = field_of(shown)
        read = form_of(shown, message, title, options)
        if words is None or read is None or read != (question, len(options)):
            return None
        return words

    return Found(question, keys, entered=entered)


def field_of(lines: list[str]) -> str | None:
    """The words in the field that follows the form, empty while it shows its hint."""
    rules = [at for at, line in enumerate(lines) if line.startswith("────")]
    if len(rules) < FEWEST or rules[-1] != len(lines) - 1 or rules[-2] < 1:
        return None
    if not lines[rules[-2] - 1].startswith("────"):
        return None
    inside = [line.strip() for line in lines[rules[-2] + 1 : -1]]
    if not inside or not inside[0].startswith(CURSOR + " ") or not all(inside):
        return None
    words = " ".join([inside[0].removeprefix(CURSOR + " ").strip(), *inside[1:]])
    return "" if words == EMPTY else words


def form_of(
    lines: list[str], message: str, title: str, options: tuple[str, ...]
) -> tuple[Question, int] | None:
    """The question of the form between the last two rules, or above the field that follows
    it, and the cursor's row."""
    if field_of(lines) is not None:
        lines = lines[: [at for at, line in enumerate(lines) if line.startswith("────")][-2]]
    rules = [at for at, line in enumerate(lines) if line.startswith("────")]
    match rules[-2:]:
        case [top, bottom] if bottom == len(lines) - 1:
            part = [line.strip() for line in lines[top + 1 : bottom]]
        case _:
            return None
    while part and not part[-1]:
        part.pop()
    if len(part) < len(options) + FEWEST or part[0] != FORM or not FORM_HINT.fullmatch(part[-1]):
        return None
    body = [line for line in part[1:-1] if line]
    rows = body[-len(options) - 1 :]
    labels = [row.removeprefix(CURSOR + " ").removeprefix(DEFAULT + " ").strip() for row in rows]
    marked = [at for at, row in enumerate(rows) if row.startswith(CURSOR)]
    head = body[: -len(options) - 1]
    if labels[:-1] != list(options) or not OTHER.fullmatch(labels[-1]) or len(marked) != 1:
        return None
    if " ".join(head) != " ".join([message, *([f"{title}:"] if title else [])]):
        return None
    question = Question("question", message, choices=tuple(map(choice, options)), typed=True)
    return question, marked[0]


def permission(lines: list[str]) -> Found | None:
    top = next((at for at in range(len(lines) - 1, -1, -1) if lines[at].startswith("╭")), None)
    if top is None or not lines[-1].startswith("╰"):
        return None
    inner = [line.strip(" │┃") for line in lines[top + 1 : -1]]
    rows = [(at, row) for at, line in enumerate(inner) if (row := ROW.fullmatch(line))]
    if len(rows) < FEWEST or [at for at, _ in rows] != list(range(rows[0][0], rows[-1][0] + 1)):
        return None
    marked = [index for index, (_, row) in enumerate(rows) if row[1]]
    hint = " ".join(line for line in inner[rows[-1][0] + 1 :] if line)
    head = [line for line in inner[: rows[0][0]] if line]
    if [int(row[2]) for _, row in rows] != list(range(1, len(rows) + 1)) or len(marked) != 1:
        return None
    if not re.search(r"esc to cancel$", hint, re.IGNORECASE) or not head:
        return None
    if START_PERMISSION in " ".join(head).lower():
        return None
    labels = tuple(choice(row[3].strip()) for _, row in rows)
    question = Question("permission", head[0], tuple(head[1:]), choices=labels)

    def keys(picked: int | None, _typed: str | None) -> Sequence[bytes]:
        return [] if picked is None else [str(picked + 1).encode()]

    return Found(question, keys)

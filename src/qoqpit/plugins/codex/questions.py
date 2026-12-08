"""Read the question Codex asks, with its keys to answer it.

The question tool's question is the agent's own words in the rollout. Codex keeps it
aside under `Queued follow-up inputs` (`? 1 question`, `shift+← to answer`) until the
person brings it forward: its title, numbered choices with the cursor mark on one, `Other`
for the person's words, and `enter submit … shift+→ main prompt` (checked on Codex
0.174.0). An approval is the numbered list that ends the screen, the cursor on one row
and a line of `enter` and `esc` hints below; its rows are reached with the arrows.
"""

import json
import re
from collections.abc import Sequence
from contextlib import suppress

from qoqpit.plugin_api import Choice, ConversationEvent, Found, Question, choice, moves

CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
ASKED = ("request_user_input", "request_user_input_async")
OPEN, CLOSE, ENTER = b"\x1b[1;2D", b"\x1b[1;2C", b"\r"
ROW = re.compile(r"(\u203a\s+)?(\d+)\.\s+(\S.*)")
FORM = re.compile(r"enter submit\s+\^\] skip\s+shift\+→ main prompt")
KEPT = ["• Queued follow-up inputs", "? 1 question", "shift+← to answer"]
APPROVAL = re.compile(r"\benter\b.*\besc\b", re.IGNORECASE)
PERMISSION = re.compile(r"would you like to|\ballow\b|\bapprov|\bpermission", re.IGNORECASE)
OTHER = "Other"
FEWEST = 2
"""The fewest choices a question offers."""


def plain_lines(screen: bytes) -> list[str]:
    raw = screen.replace(b"\r", b"").split(b"\n")
    lines = [CODES.sub(b"", line).decode(errors="replace").strip() for line in raw]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def asked_in(events: Sequence[ConversationEvent]) -> tuple[str, tuple[str, ...]] | None:
    """The one question the agent asked with its question tool since the person's last
    words, with its choices, as the rollout records them."""
    for event in reversed(events):
        if event.kind == "person":
            return None
        if event.kind == "tool-call" and event.tool in ASKED:
            with suppress(ValueError, TypeError, KeyError, AttributeError):
                (asked,) = json.loads(event.text)["questions"]
                title, options = asked["title"], asked["options"]
                words = all(isinstance(option, str) for option in options)
                if isinstance(title, str) and len(options) >= FEWEST and words:
                    return title.replace("`", ""), tuple(options)
            return None
    return None


def question_of(screen: bytes, events: Sequence[ConversationEvent]) -> Found | None:
    lines = plain_lines(screen)
    if (asked := asked_in(events)) is not None:
        return asked_question(lines, *asked)
    return approval(lines)


def asked_question(lines: list[str], title: str, options: tuple[str, ...]) -> Found | None:
    question = Question("question", title, choices=tuple(map(choice, options)), typed=True)
    at = next((at for at in range(len(lines) - 1, -1, -1) if FORM.fullmatch(lines[at])), None)
    if at is None:
        kept = any(lines[at : at + 3] == KEPT for at in range(len(lines)))
        return Found(question, lambda *_: (), OPEN, CLOSE) if kept else None
    found = rows_above(lines, at)
    if found is None or at != len(lines) - 1:
        return None
    start, labels, cursor = found
    head = [line for line in lines[:start] if line]
    if not head or head[-1] != title or [row.label for row in labels] != [*options, OTHER]:
        return None

    def keys(picked: int | None, text: str | None) -> Sequence[bytes]:
        if text is not None:
            return [moves(cursor, len(options)), " ".join(text.split()).encode(), ENTER]
        return [] if picked is None else [moves(cursor, picked), ENTER]

    return Found(question, keys)


def approval(lines: list[str]) -> Found | None:
    if not lines or not APPROVAL.search(lines[-1]):
        return None
    found = rows_above(lines, len(lines) - 1)
    if found is None:
        return None
    start, labels, cursor = found
    head: list[str] = []
    for line in reversed(lines[:start]):
        if not line and head and not head[0]:
            break
        head.insert(0, line)
    head = [line for line in head if line]
    if not head or not any(PERMISSION.search(line) for line in head):
        return None
    action = "\n".join(line.removeprefix("$ ") for line in head if line.startswith("$ "))
    text = tuple(line for line in head[1:] if not line.startswith("$ "))
    question = Question("permission", head[0], text, action, tuple(labels))

    def keys(picked: int | None, _text: str | None) -> Sequence[bytes]:
        return [] if picked is None else [moves(cursor, picked), ENTER]

    return Found(question, keys)


def rows_above(lines: list[str], at: int) -> tuple[int, list[Choice], int] | None:
    """The numbered rows that end just above a line, blank lines between them aside:
    where they start, their choices and the cursor's row."""
    end = at - 1
    while end >= 0 and not lines[end]:
        end -= 1
    start = end
    while start >= 0 and ROW.fullmatch(lines[start]):
        start -= 1
    rows = [ROW.fullmatch(line) for line in lines[start + 1 : end + 1]]
    matched = [row for row in rows if row is not None]
    marked = [index for index, row in enumerate(matched) if row[1]]
    if len(matched) < FEWEST or len(marked) != 1:
        return None
    if [int(row[2]) for row in matched] != list(range(1, len(matched) + 1)):
        return None
    labels = [choice(re.split(r"\s{2,}", row[3].strip(), maxsplit=1)[0]) for row in matched]
    return start + 1, labels, marked[0]

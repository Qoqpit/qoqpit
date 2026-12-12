"""The length of the answers asked for in a session's typed messages, as the Ona cockpit asks.

A session keeps its own choice (`SessionRecord.answer_length`), or follows the default of
`kernel.sessions.answerLength`, Very short until the person chooses another, while it has
none. A message sent with a length other than
Regular carries a short tag of that length after the person's words, for the agent alone; how
to read it (`RULES`) is in the instructions the session starts with. A command (`/` or
`!` first) goes as it was typed. The conversation shows the message without the note, with
the length it asked for (`ChatEvent.answer_length`), read back from the note itself, so that
it holds after a restart. Only a sender that asks for a length gets the note: the page for
the person's typed messages; the voice's conversation mode, another session's agent and a
plugin send without it.
"""

import re
from typing import Literal, NamedTuple

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.settings import Setting
from qoqpit.kernel.voice import BRIEF

AnswerLength = Literal["regular", "medium", "short", "veryShort"]
FIRST: AnswerLength = "veryShort"
"""What a session asks for until the person chooses another length, Mariusz's choice."""


class Length(NamedTuple):
    label: str
    about: str
    limit: int | None


LENGTHS: dict[AnswerLength, Length] = {
    "regular": Length("Regular", "As long as the agent finds useful", None),
    "medium": Length("Medium", "Up to 1,500 characters", 1500),
    "short": Length("Short", "Up to 800 characters", 800),
    "veryShort": Length("Very short", "Up to 500 characters", 500),
}

RULES = (
    "A message from the person may end with a tag such as"
    " `[Answer length: Short, max 800 characters. ...]`. Qoqpit adds it; the person did not"
    " type it. It limits only the text of your final reply to that message: at most that many"
    " characters, counting spaces. Do the work itself in full (investigate, edit, run"
    " commands, write files) as the task needs; code and file contents you write are never"
    " shortened to fit. Write the reply in the language of the conversation, in plain words:"
    " short sentences, everyday words, no preamble, filler or hedging. Do not point to line"
    " numbers, step or record IDs or file:line as if the reader remembered them; say what the"
    " thing is. Spell out an acronym the first time, or leave it out. Name a file only when"
    " needed, and say what it is for. Keep the conclusion, the key facts and any decision the"
    " person still has to make; cut repetition, background and caveats that do not change the"
    " answer. If it truly cannot fit, keep the essential part and end with a short clause on"
    " what was left out. Give just the reply, with no remark about the limit."
)
"""How the tag is read, given once in the instructions a session starts with."""
NOTE = (
    "[Answer length: {label}, max {limit} characters."
    " Final reply only, in plain words; do the work in full.]"
)
NOTED = re.compile(
    r"\[Answer length: ([^(,\]]+?)(?:, max (\d+) characters\."
    # Why: a conversation kept from before the tag holds the long note.
    r"| \((\d+) characters\)\. Qoqpit added this note)"
)


def _choice(length: Length) -> str:
    if length.limit is None:
        return length.label
    return f"{length.label} · up to {length.limit:,} characters"


DEFAULT = Setting(
    name="sessions.answerLength",
    value_type=str,
    default=FIRST,
    label="Answer length",
    description=(
        "The length new sessions ask for in typed messages. Each session can change it in its"
        " message field."
    ),
    choices=tuple(LENGTHS),
    choice_labels=tuple(_choice(length) for length in LENGTHS.values()),
    order=30,
    listed=False,
)


def note(length: AnswerLength) -> str | None:
    """The note a message asking for `length` carries; None for Regular."""
    label, _, limit = LENGTHS[length]
    return None if limit is None else NOTE.format(label=label, limit=limit)


def command(text: str) -> bool:
    """Whether `text` is a command or a shell line, which the agent does not answer in words."""
    return text.lstrip().startswith(("/", "!"))


def instruction(text: str, length: AnswerLength | None) -> str | None:
    """The note a message of `text` sent asking for `length` carries, if any."""
    return None if length is None or command(text) else note(length)


def asked(instruction: str | None) -> AnswerLength | None:
    """The length a message's instruction asked for: its note's, None for another one."""
    found = NOTED.match(instruction or "")
    if found is None:
        return None
    label, limit = found[1], int(found[2] or found[3])
    return next(
        (key for key, length in LENGTHS.items() if (length.label, length.limit) == (label, limit)),
        None,
    )


class LengthOption(ApiModel):
    id: AnswerLength
    label: str
    about: str
    """Its size in words, such as `Up to 800 characters`."""
    limit: int | None
    """The most characters the reply may have; None for Regular."""
    note: str | None
    """What the agent is given after each message sent with it; None for Regular."""


class LengthOptions(ApiModel):
    options: list[LengthOption]
    """In order, Regular first."""
    default: AnswerLength
    """The length a session without its own choice asks for (`kernel.sessions.answerLength`)."""
    spoken: str
    """The note given after every message said aloud in the voice conversation, asking for
    two or three short sentences of plain words; it replaces the typed answer length's note."""


def chosen(value: str) -> AnswerLength:
    """The setting's value as a length; Very short for one no longer offered."""
    return next((key for key in LENGTHS if key == value), FIRST)


def options(default: AnswerLength) -> LengthOptions:
    return LengthOptions(
        options=[
            LengthOption(
                id=key, label=length.label, about=length.about, limit=length.limit, note=note(key)
            )
            for key, length in LENGTHS.items()
        ],
        default=default,
        spoken=BRIEF,
    )

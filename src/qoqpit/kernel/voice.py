"""Talking to a session by voice: the choices the page's voice follows, kept as the kernel's
settings so that every client follows them. Listening and speaking themselves are the
browser's; the kernel only keeps what the person chose. The note given to the agent after a
message said aloud (`BRIEF`) is Qoqpit's own text: a setting only turns it on or off, and
`kernel.answerLengths.list` gives it to the page as `spoken`."""

import json
import re

from qoqpit.kernel.settings import Setting

BRIEF = (
    "[Spoken conversation: the person said the message above aloud, and your answer will be"
    " read to them aloud. Answer in two or three short sentences of plain, everyday words, in"
    " the language of the message. Leave out code, tables, lists and links unless asked for"
    " them, and say in words what they would show. Qoqpit added this note; the person did not"
    " say it.]"
)
LANGUAGE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*")


def _language(text: str) -> str | None:
    if text == "" or LANGUAGE.fullmatch(text):
        return None
    return "A language tag such as pl-PL or en-US, or empty for the browser's language"


def _voices(text: str) -> str | None:
    try:
        voices = json.loads(text)
    except json.JSONDecodeError:
        voices = None
    if isinstance(voices, dict) and all(
        isinstance(language, str) and isinstance(voice, str) for language, voice in voices.items()
    ):
        return None
    return "An object of a voice's name by its language"


VOICE = Setting(
    name="voice",
    value_type=bool,
    default=True,
    label="Voice",
    description="Dictate messages, hear answers read aloud and talk to a session.",
    order=20,
    listed=False,
)

READ_NEW = Setting(
    name="voiceReadNew",
    value_type=bool,
    default=False,
    label="Read new answers aloud",
    description="Read each new answer of the open session aloud as it comes.",
    order=21,
    listed=False,
)

RATES = (0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0)
"""The speeds offered, as the cockpit offers them."""

RATE = Setting(
    name="voiceRate",
    value_type=float,
    default=1.0,
    label="Speed",
    description="How fast answers are read: 1\N{MULTIPLICATION SIGN} is the voice's own pace.",
    choices=RATES,
    choice_labels=tuple(f"{rate:g}\N{MULTIPLICATION SIGN}" for rate in RATES),
    order=22,
    listed=False,
)

BRIEF_ANSWERS = Setting(
    name="voiceBriefAnswers",
    value_type=bool,
    default=True,
    label="Brief spoken answers",
    description=(
        "Ask the agent to answer each message said in the voice conversation in two or three"
        " short sentences of plain words, to be read aloud."
    ),
    order=23,
    listed=False,
)

LISTENING = Setting(
    name="voiceListening",
    value_type=str,
    default="",
    label="Listening language",
    description="The language you speak; empty follows the browser's language.",
    scope="device",
    valid=_language,
    order=24,
    listed=False,
)

VOICES = Setting(
    name="voices",
    value_type=str,
    default="{}",
    label="Voices",
    description="The voice of this device for each language, by its name.",
    scope="device",
    valid=_voices,
    order=25,
    listed=False,
)

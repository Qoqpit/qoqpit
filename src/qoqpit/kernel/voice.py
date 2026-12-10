"""Talking to a session by voice: the choices the page's voice follows, kept as the kernel's
settings so that every client follows them. Listening and speaking themselves are the
page's, through the voice engine chosen: the browser's, a cloud service's with a key kept on
the device alone, or a voice plugin's (`voice_engines.py`); the kernel only keeps what the
person chose, never a service's key. The note given to the agent after a message said aloud
(`BRIEF`) is Qoqpit's own text: a setting only turns it on or off, and
`kernel.answerLengths.list` gives it to the page as `spoken`. The progress said while the agent
works is the page's own, from the conversation's text: the settings only turn it on or off and
set its interval."""

import json
import re
from typing import Any

from qoqpit.kernel.settings import Setting

BRIEF_INSTRUCTION = BRIEF = (
    "[Spoken conversation: the person said the message above aloud, and your answer will be"
    " read to them aloud. Answer in two or three short sentences of plain, everyday words, in"
    " the language of the message. Leave out code, tables, lists and links unless asked for"
    " them, and say in words what they would show. Qoqpit added this note; the person did not"
    " say it.]"
)
LANGUAGE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*")
ENGINE = re.compile(r"[a-z][a-z0-9-]*")
BROWSER = "browser"
"""The browser's own speech, the voice engine chosen until the person chooses another."""


def _language(text: str) -> str | None:
    if text == "" or LANGUAGE.fullmatch(text):
        return None
    return "A language tag such as pl-PL or en-US, or empty for the browser's language"


def _engine(text: str) -> str | None:
    if ENGINE.fullmatch(text):
        return None
    return "A voice engine's id, such as browser or elevenlabs"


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

MODE = Setting(
    name="voiceMode",
    value_type=str,
    default="auto",
    label="Listening",
    description=(
        "Manual listens after a tap or Space and sends at the next. Auto starts listening by"
        " itself and sends after a pause."
    ),
    choices=("manual", "auto"),
    choice_labels=("Manual", "Auto"),
    order=26,
    listed=False,
)

PAUSE = Setting(
    name="voicePause",
    value_type=float,
    default=2.0,
    label="Pause before sending",
    description=(
        "How long a silence ends your turn in Auto. A new value applies from the next turn."
    ),
    choices=(1.0, 1.5, 2.0, 3.0, 4.0, 5.0),
    choice_labels=("1 second", "1.5 seconds", "2 seconds", "3 seconds", "4 seconds", "5 seconds"),
    order=27,
    listed=False,
)

TONES = Setting(
    name="voiceTones",
    value_type=bool,
    default=True,
    label="Turn tones",
    description=(
        "A short tone when listening starts, when your turn is sent and when the answer begins."
    ),
    order=28,
    listed=False,
)

PROGRESS = Setting(
    name="voiceProgress",
    value_type=bool,
    default=True,
    label="Speak progress",
    description=(
        "While the agent works on a message said aloud, say a short line about what it is"
        " doing, and say when it compacts the conversation."
    ),
    order=29,
    listed=False,
)

PROGRESS_EVERY = Setting(
    name="voiceProgressEvery",
    value_type=int,
    default=45,
    label="Progress every",
    description="How often a line of progress is said while the agent works.",
    choices=(20, 30, 45, 60, 90, 120),
    choice_labels=(
        "20 seconds",
        "30 seconds",
        "45 seconds",
        "1 minute",
        "1.5 minutes",
        "2 minutes",
    ),
    order=30,
    listed=False,
)

SPEAKER = Setting(
    name="voiceSpeaker",
    value_type=str,
    default=BROWSER,
    label="Reads aloud",
    description=(
        "The voice engine that reads answers, notes and the conversation aloud on every"
        " device: the browser's own, a cloud service's with this device's key, or a voice"
        " plugin's."
    ),
    valid=_engine,
    order=31,
    listed=False,
)

LISTENER = Setting(
    name="voiceListener",
    value_type=str,
    default=BROWSER,
    label="Writes down",
    description="The voice engine that writes down what you say on this device.",
    scope="device",
    valid=_engine,
    order=32,
    listed=False,
)

ENGINES: tuple[Setting[Any], ...] = (SPEAKER, LISTENER)
"""The voice engines chosen, drawn by the page's Voice settings, which knows the engines."""

TALK: tuple[Setting[Any], ...] = (MODE, PAUSE, TONES, PROGRESS, PROGRESS_EVERY)
"""How the conversation mode listens, marks its turns and says its progress."""

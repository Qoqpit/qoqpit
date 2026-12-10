"""Talking to a session by voice: the choices the page's voice follows, kept as the kernel's
settings so that every client follows them. Listening and speaking themselves are the
page's, through the voice engines chosen: one that reads aloud and one that writes down, the
browser's, a cloud service's with a key kept on the device alone, or a voice plugin's
(`voice_engines.py`), each chosen once for every device. Each engine that reads aloud has a
woman's and a man's voice (`PICKS`, and `BROWSER_PICKS` for the browser's own voices, which
are each device's), and the conversation speaks with one of them (`SIDE`); the kernel only
keeps what the person chose, never a service's key. The note given to the agent after a
message said aloud (`BRIEF`) is Qoqpit's own text, always given, which
`kernel.answerLengths.list` gives to the page as `spoken`. Whether new answers are read aloud
is a session's own choice in its chat, not a setting. The progress said while the agent
works is the page's own, from the conversation's text: the settings only turn it on or off and
set its interval."""

import json
import re
from typing import Any

from qoqpit.kernel.settings import Setting

BRIEF = (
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
SIDES = ("woman", "man")
RETIRED = ("kernel.voiceReadNew", "kernel.voiceBriefAnswers")
"""Settings no longer kept: reading new answers aloud is a session's own choice in its chat,
and a spoken message always asks for a brief answer."""


def _language(text: str) -> str | None:
    if text == "" or LANGUAGE.fullmatch(text):
        return None
    return "A language tag such as pl-PL or en-US, or empty for the browser's language"


def _engine(text: str) -> str | None:
    if ENGINE.fullmatch(text):
        return None
    return "A voice engine's id, such as browser or elevenlabs"


def _voices(text: str) -> str | None:
    if _named(_json(text)):
        return None
    return "An object of a voice's name by its language"


def _picks(text: str) -> str | None:
    picks = _json(text)
    if isinstance(picks, dict) and all(
        isinstance(sides, dict) and all(side in SIDES and _named(sides[side]) for side in sides)
        for sides in picks.values()
    ):
        return None
    return "An object of each engine's woman's and man's voice by its language"


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _named(voices: Any) -> bool:
    return isinstance(voices, dict) and all(isinstance(name, str) for name in voices.values())


VOICE = Setting(
    name="voice",
    value_type=bool,
    default=True,
    label="Voice",
    description="Dictate messages, hear answers read aloud and talk to a session.",
    order=20,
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
    label="Voices, as kept before",
    description=(
        "The voice of this device for each language, as kept before each engine had a"
        " woman's and a man's voice; the page carries it over into them once."
    ),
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

WRITER = Setting(
    name="voiceWriter",
    value_type=str,
    default=BROWSER,
    label="Writes down",
    description="The voice engine that writes down what you say, on every device.",
    valid=_engine,
    order=32,
    listed=False,
)

SIDE = Setting(
    name="voiceSide",
    value_type=str,
    default="man",
    label="The conversation speaks with",
    description="The voice the conversation and answers read aloud speak with.",
    choices=SIDES,
    choice_labels=("Woman's voice", "Man's voice"),
    order=33,
    listed=False,
)

PICKS = Setting(
    name="voicePicks",
    value_type=str,
    default="{}",
    label="Voices",
    description="Each engine's woman's and man's voice by language, the browser's apart.",
    valid=_picks,
    order=34,
    listed=False,
)

BROWSER_PICKS = Setting(
    name="voiceBrowserPicks",
    value_type=str,
    default="{}",
    label="This browser's voices",
    description=(
        "The woman's and the man's voice among this browser's own voices by language, which"
        " are this device's."
    ),
    scope="device",
    valid=_picks,
    order=35,
    listed=False,
)

LISTENER = Setting(
    name="voiceListener",
    value_type=str,
    default=BROWSER,
    label="Writes down on this device, as kept before",
    description=(
        "The voice engine that wrote down on this device before one was chosen for every"
        " device; the page carries it over once."
    ),
    scope="device",
    valid=_engine,
    order=36,
    listed=False,
)

ENGINES: tuple[Setting[Any], ...] = (SPEAKER, WRITER, SIDE, PICKS, BROWSER_PICKS)
"""The voice engines and voices chosen, drawn by the page's Voice settings, which knows the
engines."""

FORMER: tuple[Setting[Any], ...] = (VOICES, LISTENER)
"""What was kept before, for the page to carry over into the new choices once."""

TALK: tuple[Setting[Any], ...] = (MODE, PAUSE, TONES, PROGRESS, PROGRESS_EVERY)
"""How the conversation mode listens, marks its turns and says its progress."""

"""Voice engines that plugins add to the page's own, the browser's and the cloud services'
of Settings → Voice: an engine reads aloud, writes down what is said, or both, on the
kernel's computer, such as the local voice's models.

An engine is a `VoiceEngine` contributed to `VOICE_ENGINES`. The page lists them with
`kernel.voiceEngines.list`, offers each beside its own, and passes it the parts it reads
aloud (`kernel.voiceEngines.speak`) and the recordings of the phrases it hears
(`kernel.voiceEngines.transcribe`), the audio as base64 in both directions. An engine that
cannot work yet, such as while it installs, says why in `state`, and the page uses the
browser meanwhile; `kernel.voiceEngines.prepare` asks it to get ready when it is chosen.
"""

import base64
import binascii
import re
from collections.abc import Sequence
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field

from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, ApiModel, Namespace, NoParams, RpcError
from qoqpit.kernel.kinds import Contributions, Kind

ID = re.compile(r"[a-z][a-z0-9-]*")
TEXT_LIMIT = 2000
"""The longest part read aloud at once, in characters."""
AUDIO_LIMIT = 4 * 1024 * 1024
"""The longest recording written down at once, in base64 characters: well over the 30
seconds of 16 kHz WAV a phrase is cut at, within one WebSocket message."""

VoiceLanguage = Literal["pl", "en"]


class EngineVoice(ApiModel):
    """A voice an engine reads in: its id, its name with whose voice it is, its language and,
    where the engine knows it, whether it is a woman's or a man's, by which the page picks
    a woman's and a man's voice until the person chooses them."""

    id: str
    name: str
    language: VoiceLanguage
    is_default: bool = False
    gender: Literal["woman", "man"] | None = None


class VoiceEngineInfo(ApiModel):
    id: str
    name: str
    speaks: bool
    listens: bool
    state: str | None
    """Why the engine cannot be used yet, in a sentence, such as while it installs; None
    once it can."""
    voices: list[EngineVoice]


class VoiceEngineList(ApiModel):
    engines: list[VoiceEngineInfo]


class EngineRef(ApiModel):
    engine: str


class Speak(ApiModel):
    engine: str
    text: str = Field(min_length=1, max_length=TEXT_LIMIT)
    language: VoiceLanguage
    voice: str | None = None
    """One of the engine's voices for the language; None for its default."""


class Speech(ApiModel):
    audio: str
    """The recording, as base64."""
    type: str
    """Its media type, such as audio/wav."""


class Transcribe(ApiModel):
    engine: str
    audio: str = Field(max_length=AUDIO_LIMIT)
    """The recording of one phrase, as base64, in a format the engine reads (WAV at least)."""
    language: VoiceLanguage


class Transcript(ApiModel):
    text: str


class VoiceEngineError(Exception):
    """An engine could not read aloud or write down; the message says why, in a sentence."""


@runtime_checkable
class VoiceEngine(Protocol):
    """An engine that reads aloud, writes down what is said, or both.

    `id` is unique among the engines and is the value `kernel.voiceSpeaker` and
    `kernel.voiceWriter` keep; `name` is shown in Settings → Voice. `state()` is read
    each time the page lists the engines and costs nothing; it gives why the engine cannot
    be used yet, or None. `prepare()` starts what the engine needs before it is used, such
    as an install, and returns at once. `speak` gives a WAV recording of `text` in `voice`,
    `transcribe` the words of a recording; both raise `VoiceEngineError` with the reason.
    """

    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def speaks(self) -> bool: ...

    @property
    def listens(self) -> bool: ...

    def state(self) -> str | None: ...

    def voices(self) -> Sequence[EngineVoice]: ...

    async def prepare(self) -> None: ...

    async def speak(self, text: str, language: VoiceLanguage, voice: str | None) -> bytes: ...

    async def transcribe(self, audio: bytes, language: VoiceLanguage) -> str: ...


VOICE_ENGINES: Kind[VoiceEngine] = Kind("voice-engines", VoiceEngine, lambda engine: engine.id)


def info(engine: VoiceEngine) -> VoiceEngineInfo:
    return VoiceEngineInfo(
        id=engine.id,
        name=engine.name,
        speaks=engine.speaks,
        listens=engine.listens,
        state=engine.state(),
        voices=list(engine.voices()),
    )


def engine_of(contributions: Contributions, id: str) -> VoiceEngine:
    given = contributions.of(VOICE_ENGINES).get(id)
    if given is None:
        raise RpcError(INVALID_PARAMS, f"No voice engine {id}")
    return given.implementation


def refused(engine: VoiceEngine, error: VoiceEngineError) -> RpcError:
    return RpcError(REFUSED, "Refused", {"reason": str(error), "engine": engine.id})


async def speech(engine: VoiceEngine, params: Speak) -> Speech:
    if not engine.speaks:
        raise RpcError(INVALID_PARAMS, f"{engine.name} does not read aloud")
    try:
        audio = await engine.speak(params.text, params.language, params.voice)
    except VoiceEngineError as error:
        raise refused(engine, error) from error
    return Speech(audio=base64.b64encode(audio).decode(), type="audio/wav")


async def transcript(engine: VoiceEngine, params: Transcribe) -> Transcript:
    if not engine.listens:
        raise RpcError(INVALID_PARAMS, f"{engine.name} does not write down")
    try:
        audio = base64.b64decode(params.audio, validate=True)
    except binascii.Error as error:
        raise RpcError(INVALID_PARAMS, "The recording is not base64") from error
    try:
        text = await engine.transcribe(audio, params.language)
    except VoiceEngineError as error:
        raise refused(engine, error) from error
    return Transcript(text=text.strip())


def declare(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.list")
    async def list_engines(_params: NoParams) -> VoiceEngineList:
        """The voice engines the plugins add, by name, each with its voices and why it
        cannot be used yet, if it cannot."""
        engines = [given.implementation for given in contributions.of(VOICE_ENGINES).values()]
        return VoiceEngineList(engines=[info(engine) for engine in sorted(engines, key=_name)])

    @namespace.method("voiceEngines.prepare")
    async def prepare(params: EngineRef) -> VoiceEngineInfo:
        """Ask an engine to get ready, as when the person chooses it: an engine not
        installed yet starts installing in the background. Returns at once."""
        engine = engine_of(contributions, params.engine)
        await engine.prepare()
        return info(engine)

    @namespace.method("voiceEngines.speak")
    async def speak(params: Speak) -> Speech:
        """One part read aloud by an engine, as a WAV recording in base64. Refused, with
        the reason, while the engine cannot read."""
        return await speech(engine_of(contributions, params.engine), params)

    @namespace.method("voiceEngines.transcribe")
    async def transcribe(params: Transcribe) -> Transcript:
        """What was said in the recording of one phrase, written down by an engine. Refused,
        with the reason, while the engine cannot listen."""
        return await transcript(engine_of(contributions, params.engine), params)


def _name(engine: VoiceEngine) -> str:
    return engine.name.casefold()

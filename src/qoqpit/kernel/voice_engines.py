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
    """A voice an engine reads in: its id, its name with whose voice it is, and its
    language."""

    id: str
    name: str
    language: VoiceLanguage
    is_default: bool = False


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


class VoiceTemplate(ApiModel):
    """An engine's own custom voice template, from a recording or a file."""

    id: str
    name: str


class CopyVoice(ApiModel):
    engine: str
    name: str = Field(min_length=1)
    """The name of the new voice."""
    audio: str = Field(max_length=AUDIO_LIMIT)
    """The recording, as base64, in WAV or another format the engine reads."""


class CopyVoiceResult(ApiModel):
    voice: EngineVoice


class RenameVoice(ApiModel):
    engine: str
    voice: str
    """The id of the custom voice."""
    name: str = Field(min_length=1)
    """The new name."""


class RemoveVoice(ApiModel):
    engine: str
    voice: str
    """The id of the custom voice to remove."""


@runtime_checkable
class VoiceEngine(Protocol):
    """An engine that reads aloud, writes down what is said, or both.

    `id` is unique among the engines and is the value `kernel.voiceSpeaker` and
    `kernel.voiceListener` keep; `name` is shown in Settings → Voice. `state()` is read
    each time the page lists the engines and costs nothing; it gives why the engine cannot
    be used yet, or None. `prepare()` starts what the engine needs before it is used, such
    as an install, and returns at once. `speak` gives a WAV recording of `text` in `voice`,
    `transcribe` the words of a recording; both raise `VoiceEngineError` with the reason.
    An engine that can make a voice from a recording gives `templates()` and `copy`; one
    that can rename or remove them gives `rename` and `remove`.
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

    def templates(self) -> Sequence[VoiceTemplate]:
        """The custom voices kept in the person's account on the service, each with an
        id and a name; empty when the service does not make custom voices."""
        ...

    async def copy(self, name: str, audio: bytes) -> EngineVoice:
        """Make a custom voice from a recording, named `name`, and return its voice; raises
        `VoiceEngineError` when it fails."""
        ...

    async def rename(self, voice: str, name: str) -> None:
        """Rename the custom voice `voice`; raises `VoiceEngineError` on failure."""
        ...

    async def remove(self, voice: str) -> None:
        """Remove the custom voice `voice`; raises `VoiceEngineError` on failure."""
        ...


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


def _list_decl(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.list")
    async def list_engines(_params: NoParams) -> VoiceEngineList:
        """The voice engines the plugins add, by name, each with its voices and why it
        cannot be used yet, if it cannot."""
        engines = [given.implementation for given in contributions.of(VOICE_ENGINES).values()]
        return VoiceEngineList(engines=[info(engine) for engine in sorted(engines, key=_name)])


def _prepare_decl(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.prepare")
    async def prepare(params: EngineRef) -> VoiceEngineInfo:
        """Ask an engine to get ready, as when the person chooses it: an engine not
        installed yet starts installing in the background. Returns at once."""
        engine = engine_of(contributions, params.engine)
        await engine.prepare()
        return info(engine)


def _speak_decl(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.speak")
    async def speak(params: Speak) -> Speech:
        """One part read aloud by an engine, as a WAV recording in base64. Refused, with
        the reason, while the engine cannot read."""
        return await speech(engine_of(contributions, params.engine), params)


def _transcribe_decl(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.transcribe")
    async def transcribe(params: Transcribe) -> Transcript:
        """What was said in the recording of one phrase, written down by an engine. Refused,
        with the reason, while the engine cannot listen."""
        return await transcript(engine_of(contributions, params.engine), params)


def _templates_decl(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.templates")
    async def templates(params: EngineRef) -> VoiceTemplateList:
        """The custom voices kept in the person's account on the service."""
        engine = engine_of(contributions, params.engine)
        return VoiceTemplateList(templates=list(engine.templates()))


def _copy_voice_decl(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.copyVoice")
    async def copy_voice(params: CopyVoice) -> CopyVoiceResult:
        """Make a custom voice from a recording, with the given name."""
        engine = engine_of(contributions, params.engine)
        try:
            audio = base64.b64decode(params.audio, validate=True)
        except binascii.Error as error:
            raise RpcError(INVALID_PARAMS, "The recording is not base64") from error
        try:
            voice = await engine.copy(params.name, audio)
        except VoiceEngineError as error:
            raise refused(engine, error) from error
        return CopyVoiceResult(voice=voice)


def _rename_voice_decl(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.renameVoice")
    async def rename_voice(params: RenameVoice) -> EngineVoice:
        """Rename a custom voice."""
        engine = engine_of(contributions, params.engine)
        try:
            await engine.rename(params.voice, params.name)
        except VoiceEngineError as error:
            raise refused(engine, error) from error
        for voice in engine.voices():
            if voice.id == params.voice:
                return voice
        raise RpcError(INVALID_PARAMS, "The voice is no longer listed")


def _remove_voice_decl(namespace: Namespace, contributions: Contributions) -> None:
    @namespace.method("voiceEngines.removeVoice")
    async def remove_voice(params: RemoveVoice) -> NoParams:
        """Remove a custom voice."""
        engine = engine_of(contributions, params.engine)
        try:
            await engine.remove(params.voice)
        except VoiceEngineError as error:
            raise refused(engine, error) from error
        return NoParams()


def declare(namespace: Namespace, contributions: Contributions) -> None:
    _list_decl(namespace, contributions)
    _prepare_decl(namespace, contributions)
    _speak_decl(namespace, contributions)
    _transcribe_decl(namespace, contributions)
    _templates_decl(namespace, contributions)
    _copy_voice_decl(namespace, contributions)
    _rename_voice_decl(namespace, contributions)
    _remove_voice_decl(namespace, contributions)


class VoiceTemplateList(ApiModel):
    templates: list[VoiceTemplate]


def _name(engine: VoiceEngine) -> str:
    return engine.name.casefold()

"""The contract tests every voice engine passes, and a fake voice engine.

An implementation runs the suite by naming itself in a subclass:

    class TestMyEngine(VoiceEngineContract):
        @pytest.fixture
        def engine(self) -> VoiceEngine:
            return MyEngine()

The suite asks the engine to get ready and waits for its `state` to clear, up to
`READY_WAIT` seconds, before it reads aloud and writes down; an engine that installs
something names, in its fixture, a stand-in for what it installs. The suite knows only
the contract and the kernel's public API.
"""

import base64
import io
import wave
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import get_args

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.voice_engines import (
    ID,
    VOICE_ENGINES,
    EngineVoice,
    VoiceEngine,
    VoiceEngineError,
    VoiceLanguage,
    VoiceTemplate,
)

READY_WAIT = 30.0
RATE = 16000


def silence(seconds: float = 0.5, rate: int = RATE) -> bytes:
    """A WAV recording of `seconds` of silence."""
    out = io.BytesIO()
    with wave.open(out, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(rate)
        sound.writeframes(b"\0\0" * int(seconds * rate))
    return out.getvalue()


@dataclass
class FakeVoiceEngine:
    """An engine that reads every part as half a second of silence and hears `heard`; it is
    not ready until `prepare` is called, and fails with `reason` when one is given."""

    id: str = "fake-voice"
    name: str = "Fake voice"
    speaks: bool = True
    listens: bool = True
    heard: str = "Fake words."
    reason: str | None = None
    ready: bool = False
    spoken: list[tuple[str, str, str | None]] = field(default_factory=list)

    def state(self) -> str | None:
        return None if self.ready else "The fake voice is not ready yet."

    def voices(self) -> Sequence[EngineVoice]:
        return (
            EngineVoice(id="ola", name="Ola (woman)", language="pl", is_default=True),
            EngineVoice(id="tom", name="Tom (man)", language="en", is_default=True),
        )

    async def prepare(self) -> None:
        self.ready = True

    async def speak(self, text: str, language: VoiceLanguage, voice: str | None) -> bytes:
        if self.reason is not None:
            raise VoiceEngineError(self.reason)
        self.spoken.append((text, language, voice))
        return silence()

    async def transcribe(self, audio: bytes, language: VoiceLanguage) -> str:  # noqa: ARG002 - the fake hears the same words in every language
        if self.reason is not None:
            raise VoiceEngineError(self.reason)
        return self.heard if audio else ""

    def templates(self) -> Sequence[VoiceTemplate]:

        return ()

    async def copy(self, name: str, audio: bytes) -> EngineVoice:  # noqa: ARG002 - stub
        raise VoiceEngineError("The fake engine does not make custom voices.")

    async def rename(self, voice: str, name: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("The fake engine cannot rename voices.")

    async def remove(self, voice: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("The fake engine cannot remove voices.")


class VoiceEngineContract:
    @pytest.fixture
    def engine(self) -> VoiceEngine:
        raise NotImplementedError("a subclass names the implementation in this fixture")

    @pytest.fixture
    def kernel(self, engine: VoiceEngine, tmp_path: Path) -> Kernel:
        kernel = Kernel(tmp_path)
        if engine.id not in kernel.contributions.of(VOICE_ENGINES):
            kernel.contributions.add(VOICE_ENGINES, "contract", engine)
        return kernel

    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"

    async def ready(self, kernel: Kernel, engine: VoiceEngine) -> None:
        await kernel.call("kernel.voiceEngines.prepare", {"engine": engine.id})
        with anyio.fail_after(READY_WAIT):
            while engine.state() is not None:  # noqa: ASYNC110 - an engine sets no event as it gets ready
                await anyio.sleep(0.1)

    def test_follows_the_protocol(self, engine: VoiceEngine) -> None:
        assert isinstance(engine, VoiceEngine)

    def test_its_id_name_and_kinds(self, engine: VoiceEngine) -> None:
        assert ID.fullmatch(engine.id)
        assert engine.name.strip()
        assert "\n" not in engine.name
        assert engine.speaks or engine.listens

    def test_its_voices_have_a_language_and_one_default_each(self, engine: VoiceEngine) -> None:
        voices = list(engine.voices())
        assert len({(voice.language, voice.id) for voice in voices}) == len(voices)
        for language in get_args(VoiceLanguage):
            defaults = [v for v in voices if v.language == language and v.is_default]
            assert len(defaults) <= 1
        assert all(voice.name.strip() and "\n" not in voice.name for voice in voices)
        assert bool(voices) == engine.speaks

    def test_its_state_is_a_sentence_or_none(self, engine: VoiceEngine) -> None:
        state = engine.state()
        assert state is None or (state.strip() and "\n" not in state)

    @pytest.mark.anyio
    async def test_it_is_listed_with_its_voices(self, kernel: Kernel, engine: VoiceEngine) -> None:
        listed = await kernel.call("kernel.voiceEngines.list")
        found = next(each for each in listed["engines"] if each["id"] == engine.id)
        assert found["name"] == engine.name
        assert [voice["id"] for voice in found["voices"]] == [v.id for v in engine.voices()]

    @pytest.mark.anyio
    async def test_once_ready_it_reads_each_language_in_each_voice(
        self, kernel: Kernel, engine: VoiceEngine
    ) -> None:
        if not engine.speaks:
            pytest.skip("the engine does not read aloud")
        await self.ready(kernel, engine)
        asked = [(v.language, v.id) for v in engine.voices()] + [("pl", None), ("en", None)]
        for language, voice in asked:
            text = "Dzień dobry." if language == "pl" else "Good morning."
            params = {"engine": engine.id, "text": text, "language": language, "voice": voice}
            speech = await kernel.call("kernel.voiceEngines.speak", params)
            assert speech["type"] == "audio/wav"
            with wave.open(io.BytesIO(base64.b64decode(speech["audio"]))) as sound:
                assert sound.getnframes() > 0

    @pytest.mark.anyio
    async def test_once_ready_it_writes_down_a_recording(
        self, kernel: Kernel, engine: VoiceEngine
    ) -> None:
        if not engine.listens:
            pytest.skip("the engine does not write down")
        await self.ready(kernel, engine)
        for language in get_args(VoiceLanguage):
            audio = base64.b64encode(silence()).decode()
            params = {"engine": engine.id, "audio": audio, "language": language}
            written = await kernel.call("kernel.voiceEngines.transcribe", params)
            assert isinstance(written["text"], str)
            assert written["text"] == written["text"].strip()

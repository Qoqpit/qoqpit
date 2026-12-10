"""The cloud voice plugins: their declarative properties, their settings, and the key never
returned. The speaking and writing-down tests that require a real API key are in the
page-level test (test_voice_cloud_page.py) which routes the cloud services in the browser."""

from pathlib import Path
from typing import get_args

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.voice_engines import ID, VoiceEngine, VoiceEngineError, VoiceLanguage
from qoqpit.plugins.deepinfra_voice.plugin import DeepInfraVoice
from qoqpit.plugins.elevenlabs_voice.plugin import ElevenLabsVoice
from qoqpit.plugins.groq_voice.plugin import GroqVoice


class TestElevenLabsDeclarative:
    """Declarative properties that need no API key."""

    @pytest.fixture
    def engine(self) -> ElevenLabsVoice:
        return ElevenLabsVoice(key="sk_test")

    def test_follows_the_protocol(self, engine: ElevenLabsVoice) -> None:
        assert isinstance(engine, VoiceEngine)

    def test_its_id_name_and_kinds(self, engine: ElevenLabsVoice) -> None:
        assert ID.fullmatch(engine.id)
        assert engine.id == "elevenlabs"
        assert engine.name.strip()
        assert engine.speaks is True
        assert engine.listens is True

    def test_its_voices_have_a_language_and_one_default_each(self, engine: ElevenLabsVoice) -> None:
        voices = list(engine.voices())
        assert len(voices) == 4  # 2 languages x 2 voices
        for language in get_args(VoiceLanguage):
            defaults = [v for v in voices if v.language == language and v.is_default]
            assert len(defaults) == 1

    def test_its_state_is_none_when_the_key_is_set(self, engine: ElevenLabsVoice) -> None:
        assert engine.state() is None

    def test_missing_key_makes_it_not_ready(self) -> None:
        engine = ElevenLabsVoice()
        assert engine.state() is not None

    def test_its_voices_include_default_elevenlabs_voices(self, engine: ElevenLabsVoice) -> None:
        names = {v.name for v in engine.voices()}
        assert "George (male)" in names
        assert "Sarah (female)" in names


class TestDeepInfraDeclarative:
    @pytest.fixture
    def engine(self) -> DeepInfraVoice:
        return DeepInfraVoice(key="sk_test")

    def test_follows_the_protocol(self, engine: DeepInfraVoice) -> None:
        assert isinstance(engine, VoiceEngine)

    def test_its_id_name_and_kinds(self, engine: DeepInfraVoice) -> None:
        assert ID.fullmatch(engine.id)
        assert engine.id == "deepinfra"
        assert engine.speaks is True
        assert engine.listens is True

    def test_its_voices_include_chatterbox_default(self, engine: DeepInfraVoice) -> None:
        voices = list(engine.voices())
        assert len(voices) >= 2  # at least pl+en for chatterbox
        assert any(v.name == "Chatterbox's own voice" for v in voices)

    def test_state_is_none_when_key_is_set(self, engine: DeepInfraVoice) -> None:
        assert engine.state() is None

    def test_missing_key_makes_it_not_ready(self) -> None:
        engine = DeepInfraVoice()
        assert engine.state() is not None


class TestGroqDeclarative:
    @pytest.fixture
    def engine(self) -> GroqVoice:
        return GroqVoice(key="gsk_test")

    def test_follows_the_protocol(self, engine: GroqVoice) -> None:
        assert isinstance(engine, VoiceEngine)

    def test_its_id_name_and_kinds(self, engine: GroqVoice) -> None:
        assert ID.fullmatch(engine.id)
        assert engine.id == "groq"
        assert engine.name == "Groq (Whisper)"
        assert engine.speaks is False
        assert engine.listens is True
        assert engine.voices() == ()

    def test_state_is_none_when_key_is_set(self, engine: GroqVoice) -> None:
        assert engine.state() is None

    def test_missing_key_makes_it_not_ready(self) -> None:
        engine = GroqVoice()
        assert engine.state() is not None

    def test_speaking_raises(self, engine: GroqVoice) -> None:
        with pytest.raises(VoiceEngineError, match="does not read aloud"):
            anyio.run(engine.speak, "Hello", "en", None)

    def test_transcribing_without_key_raises(self) -> None:
        engine = GroqVoice()
        with pytest.raises(VoiceEngineError, match="No Groq key"):
            anyio.run(engine.transcribe, b"\0\0" * 1600, "en")


class TestVoicePluginsInKernel:
    """The plugins loaded in the kernel."""

    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"

    @pytest.fixture
    def kernel(self, tmp_path: Path) -> Kernel:
        k = Kernel(tmp_path)
        anyio.run(k.start)
        return k

    def test_engines_are_listed(self, kernel: Kernel) -> None:
        engines = anyio.run(kernel.call, "kernel.voiceEngines.list", {})
        ids = [e["id"] for e in engines["engines"]]
        assert "elevenlabs" in ids
        assert "deepinfra" in ids
        assert "groq" in ids
        assert "local" in ids

    def test_elevenlabs_key_is_a_secret_that_never_comes_back(self, kernel: Kernel) -> None:
        settings = anyio.run(kernel.call, "kernel.settings.list", {})
        found = [s for s in settings["settings"] if s["key"] == "elevenlabs-voice.key"]
        assert len(found) == 1
        assert found[0]["secret"] is True
        assert found[0]["value"] is None  # secrets never return their value
        assert found[0]["isSet"] is False

    def test_setting_the_key_makes_the_engine_ready(self, kernel: Kernel) -> None:
        anyio.run(
            kernel.call,
            "kernel.settings.set",
            {"key": "elevenlabs-voice.key", "value": "sk_test_secret"},
        )
        engines = anyio.run(kernel.call, "kernel.voiceEngines.list", {})
        eleven = next(e for e in engines["engines"] if e["id"] == "elevenlabs")
        assert eleven["state"] is None  # Ready once the key is set

        # The value returned is null for a secret
        got = anyio.run(kernel.call, "kernel.settings.get", {"key": "elevenlabs-voice.key"})
        assert got["value"] is None

    def test_deepinfra_key_is_a_secret(self, kernel: Kernel) -> None:
        settings = anyio.run(kernel.call, "kernel.settings.list", {})
        found = [s for s in settings["settings"] if s["key"] == "deepinfra-voice.key"]
        assert len(found) == 1
        assert found[0]["secret"] is True

    def test_groq_key_is_a_secret(self, kernel: Kernel) -> None:
        settings = anyio.run(kernel.call, "kernel.settings.list", {})
        found = [s for s in settings["settings"] if s["key"] == "groq-voice.key"]
        assert len(found) == 1
        assert found[0]["secret"] is True

    def test_elevenlabs_model_setting(self, kernel: Kernel) -> None:
        settings = anyio.run(kernel.call, "kernel.settings.list", {})
        found = [s for s in settings["settings"] if s["key"] == "elevenlabs-voice.model"]
        assert len(found) == 1
        assert found[0]["type"] == "string"
        assert found[0]["secret"] is False
        assert not any(KEY in str(found).encode() for KEY in [b"sk_test", b"secret"])

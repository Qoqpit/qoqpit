"""ElevenLabs voice engine: reads aloud and writes down what is said."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

import anyio
import anyio.to_thread

from qoqpit.plugin_api import (
    VOICE_ENGINES,
    EngineVoice,
    Plugin,
    Setting,
    VoiceEngineError,
    VoiceLanguage,
    VoiceTemplate,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

ELEVEN = "https://api.elevenlabs.io/v1"
MODEL_CHOICES = ("eleven_flash_v2_5", "eleven_multilingual_v2")
MODEL_LABELS = (
    "Flash v2.5 (default): starts at once, half a credit a character",
    "Multilingual v2: the richest sound, a credit a character",
)
VOICES = (
    EngineVoice(id="JBFqnCBsd6RMkjVDRZzb", name="George (male)", language="pl", is_default=True),
    EngineVoice(id="JBFqnCBsd6RMkjVDRZzb", name="George (male)", language="en", is_default=True),
    EngineVoice(id="EXAVITQu4vr4xnSDxMaL", name="Sarah (female)", language="pl"),
    EngineVoice(id="EXAVITQu4vr4xnSDxMaL", name="Sarah (female)", language="en"),
)
TIMEOUT = 60


def _error(answer: Any) -> VoiceEngineError:
    try:
        body = json.loads(answer.read() or "{}")
    except (json.JSONDecodeError, OSError):
        body = {}
    detail = body.get("detail") or body.get("error") or {}
    said = detail.get("message") if isinstance(detail, dict) else str(detail)
    refused = answer.status in (401, 403)
    lead = "ElevenLabs refused the API key" if refused else f"ElevenLabs answered {answer.status}"
    return VoiceEngineError(f"{lead}: {said}" if said else lead)


def _fetch(request: urllib.request.Request) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310 - the voice service's address
            return bytes(answer.read())
    except urllib.error.HTTPError as error:
        raise _error(error) from error
    except OSError as error:
        raise VoiceEngineError(f"ElevenLabs did not answer: {error}") from error


class ElevenLabsVoice:
    id = "elevenlabs"
    name = "ElevenLabs"
    speaks = True
    listens = True

    def __init__(self, key: str = "", model: str = MODEL_CHOICES[0]) -> None:
        self._key = key
        self._model = model

    def state(self) -> str | None:
        if not self._key:
            return "ElevenLabs needs an API key in Settings → Voice."
        return None

    def voices(self) -> Sequence[EngineVoice]:
        return VOICES

    async def prepare(self) -> None:
        pass

    async def speak(self, text: str, language: VoiceLanguage, voice: str | None) -> bytes:
        if not self._key:
            raise VoiceEngineError("No ElevenLabs key is set.")
        voice_id = voice or "JBFqnCBsd6RMkjVDRZzb"
        data = json.dumps(
            {
                "text": text,
                "model_id": self._model,
                **({"language_code": language} if self._model.startswith("eleven_flash") else {}),
            }
        ).encode()
        request = urllib.request.Request(  # noqa: S310 - the voice service's address
            f"{ELEVEN}/text-to-speech/{voice_id}?output_format=mp3_44100_128",
            data=data,
            headers={"xi-api-key": self._key, "Content-Type": "application/json"},
            method="POST",
        )
        return await anyio.to_thread.run_sync(_fetch, request)

    def templates(self) -> Sequence[VoiceTemplate]:
        return ()

    async def copy(self, name: str, audio: bytes) -> EngineVoice:  # noqa: ARG002 - stub
        raise VoiceEngineError("ElevenLabs custom voice cloning from a recording is not built yet.")

    async def rename(self, voice: str, name: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("ElevenLabs voice renaming is not built yet.")

    async def remove(self, voice: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("ElevenLabs voice removal is not built yet.")

    async def transcribe(self, audio: bytes, language: VoiceLanguage) -> str:  # noqa: ARG002 - language for future use
        if not self._key:
            raise VoiceEngineError("No ElevenLabs key is set.")
        boundary = "qoqpit-elevenlabs"
        body = (
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="model_id"\r\n\r\n'
                f"scribe_v2\r\n"
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="tag_audio_events"\r\n\r\n'
                f"false\r\n"
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
                f"Content-Type: audio/wav\r\n\r\n"
            ).encode()
            + audio
            + f"\r\n--{boundary}--\r\n".encode()
        )
        request = urllib.request.Request(  # noqa: S310 - the voice service's address
            f"{ELEVEN}/speech-to-text",
            data=body,
            headers={
                "xi-api-key": self._key,
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
            method="POST",
        )
        result = await anyio.to_thread.run_sync(_fetch, request)
        return str(json.loads(result).get("text", ""))


def setup(plugin: Plugin) -> None:
    key = plugin.setting(
        Setting(
            name="key",
            value_type=str,
            default="",
            label="ElevenLabs API key",
            description=(
                "The text or the sound leaves this computer for ElevenLabs, which charges for "
                "the service by your plan's credits. From elevenlabs.io → Developers → API keys, "
                "with Text to Speech, Speech to Text and Voices allowed."
            ),
            secret=True,
            order=10,
        )
    )
    model_setting = plugin.setting(
        Setting(
            name="model",
            value_type=str,
            default=MODEL_CHOICES[0],
            label="ElevenLabs model",
            description="The model ElevenLabs reads with.",
            choices=MODEL_CHOICES,
            choice_labels=MODEL_LABELS,
            order=11,
        )
    )

    engine = ElevenLabsVoice()
    plugin.contribute(VOICE_ENGINES, engine)

    def update() -> None:
        engine._key = plugin.value(key)  # noqa: SLF001 - setup updates its own engine
        engine._model = plugin.value(model_setting)  # noqa: SLF001 - setup updates its own engine

    update()
    plugin.watch(key, lambda _value, _device: update())
    plugin.watch(model_setting, lambda _value, _device: update())

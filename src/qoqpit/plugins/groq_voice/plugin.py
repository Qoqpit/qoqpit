"""Groq voice engine: writes down what is said with Whisper large-v3."""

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

GROQ = "https://api.groq.com/openai/v1"
TIMEOUT = 60


def _error(answer: Any) -> VoiceEngineError:
    try:
        body = json.loads(answer.read() or "{}")
    except (json.JSONDecodeError, OSError):
        body = {}
    detail = body.get("error") or {}
    said = detail.get("message") if isinstance(detail, dict) else str(detail)
    refused = answer.status in (401, 403)
    lead = "Groq refused the API key" if refused else f"Groq answered {answer.status}"
    return VoiceEngineError(f"{lead}: {said}" if said else lead)


def _fetch(request: urllib.request.Request) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310 - the voice service's address
            return bytes(answer.read())
    except urllib.error.HTTPError as error:
        raise _error(error) from error
    except OSError as error:
        raise VoiceEngineError(f"Groq did not answer: {error}") from error


class GroqVoice:
    id = "groq"
    name = "Groq (Whisper)"
    speaks = False
    listens = True

    def __init__(self, key: str = "") -> None:
        self._key = key

    def state(self) -> str | None:
        if not self._key:
            return "Groq needs an API key in Settings → Voice."
        return None

    def voices(self) -> Sequence[EngineVoice]:
        return ()

    async def prepare(self) -> None:
        pass

    def templates(self) -> Sequence[VoiceTemplate]:
        return ()

    async def copy(self, name: str, audio: bytes) -> EngineVoice:  # noqa: ARG002 - stub
        raise VoiceEngineError("Groq does not make custom voices.")

    async def rename(self, voice: str, name: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("Groq cannot rename voices.")

    async def remove(self, voice: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("Groq cannot remove voices.")

    async def speak(self, text: str, language: VoiceLanguage, voice: str | None) -> bytes:  # noqa: ARG002 - stub
        raise VoiceEngineError("Groq does not read aloud.")

    async def transcribe(self, audio: bytes, language: VoiceLanguage) -> str:  # noqa: ARG002 - language for future use
        if not self._key:
            raise VoiceEngineError("No Groq key is set.")
        boundary = "qoqpit-groq"
        body = (
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="model"\r\n\r\n'
                f"whisper-large-v3\r\n"
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="temperature"\r\n\r\n'
                f"0\r\n"
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
                f"Content-Type: audio/wav\r\n\r\n"
            ).encode()
            + audio
            + f"\r\n--{boundary}--\r\n".encode()
        )
        request = urllib.request.Request(  # noqa: S310 - the voice service's address
            f"{GROQ}/audio/transcriptions",
            data=body,
            headers={
                "Authorization": f"Bearer {self._key}",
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
            label="Groq API key",
            description=(
                "The sound leaves this computer for Groq, which has a free tier and charges "
                "a fraction of a cent a minute beyond it. From console.groq.com → API Keys."
            ),
            secret=True,
            order=10,
        )
    )

    engine = GroqVoice()
    plugin.contribute(VOICE_ENGINES, engine)

    def update() -> None:
        engine._key = plugin.value(key)  # noqa: SLF001 - setup updates its own engine

    update()
    plugin.watch(key, lambda _value, _device: update())

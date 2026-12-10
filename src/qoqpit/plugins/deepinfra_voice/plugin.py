"""DeepInfra voice engine: reads aloud with Chatterbox and writes down with Whisper."""

from __future__ import annotations

import base64
import binascii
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

DEEPINFRA = "https://api.deepinfra.com/v1"
CHATTERBOX = "ResembleAI/chatterbox-multilingual"
CHATTERBOX_VOICE = "chatterbox"
TIMEOUT = 90


def _error(answer: Any) -> VoiceEngineError:
    try:
        body = json.loads(answer.read() or "{}")
    except (json.JSONDecodeError, OSError):
        body = {}
    detail = body.get("detail") or body.get("error") or {}
    said = detail.get("message") if isinstance(detail, dict) else str(detail)
    refused = answer.status in (401, 403)
    lead = "DeepInfra refused the API key" if refused else f"DeepInfra answered {answer.status}"
    return VoiceEngineError(f"{lead}: {said}" if said else lead)


def _fetch(request: urllib.request.Request) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310 - the voice service's address
            return bytes(answer.read())
    except urllib.error.HTTPError as error:
        raise _error(error) from error
    except OSError as error:
        raise VoiceEngineError(f"DeepInfra did not answer: {error}") from error


class DeepInfraVoice:
    id = "deepinfra"
    name = "DeepInfra"
    speaks = True
    listens = True

    def __init__(self, key: str = "") -> None:
        self._key = key
        self._account_voices: list[EngineVoice] = []

    def state(self) -> str | None:
        if not self._key:
            return "DeepInfra needs an API key in Settings → Voice."
        return None

    def voices(self) -> Sequence[EngineVoice]:
        own = [
            EngineVoice(
                id=CHATTERBOX_VOICE, name="Chatterbox's own voice", language="pl", is_default=True
            ),
            EngineVoice(
                id=CHATTERBOX_VOICE, name="Chatterbox's own voice", language="en", is_default=True
            ),
        ]
        for voice in self._account_voices:
            own.extend(
                [
                    EngineVoice(id=voice.id, name=voice.name, language="pl"),
                    EngineVoice(id=voice.id, name=voice.name, language="en"),
                ]
            )
        return own

    async def prepare(self) -> None:
        pass

    async def speak(self, text: str, language: VoiceLanguage, voice: str | None) -> bytes:
        if not self._key:
            raise VoiceEngineError("No DeepInfra key is set.")
        data = json.dumps(
            {
                "text": text,
                "language_id": language,
                "response_format": "mp3",
                **({} if voice is None or voice == CHATTERBOX_VOICE else {"voice_id": voice}),
            }
        ).encode()
        request = urllib.request.Request(  # noqa: S310 - the voice service's address
            f"{DEEPINFRA}/inference/{CHATTERBOX}",
            data=data,
            headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
            method="POST",
        )
        content = await anyio.to_thread.run_sync(_fetch, request)
        # Try to detect JSON responses from DeepInfra
        try:
            parsed = json.loads(content)
            audio = parsed.get("audio", "")
            if audio.startswith("data:"):
                _, encoded = audio.split(",", 1)
                return base64.b64decode(encoded)
            return base64.b64decode(audio) if audio else b""
        except (json.JSONDecodeError, binascii.Error, ValueError):
            return content

    def templates(self) -> Sequence[VoiceTemplate]:
        return tuple(VoiceTemplate(id=v.id, name=v.name) for v in self._account_voices)

    async def copy(self, name: str, audio: bytes) -> EngineVoice:  # noqa: ARG002 - stub
        raise VoiceEngineError("DeepInfra custom voice cloning from a recording is not built yet.")

    async def rename(self, voice: str, name: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("DeepInfra voice renaming is not built yet.")

    async def remove(self, voice: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("DeepInfra voice removal is not built yet.")

    async def transcribe(self, audio: bytes, language: VoiceLanguage) -> str:  # noqa: ARG002 - language for future use
        if not self._key:
            raise VoiceEngineError("No DeepInfra key is set.")
        boundary = "qoqpit-deepinfra"
        body = (
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="audio"; filename="speech.wav"\r\n'
                f"Content-Type: audio/wav\r\n\r\n"
            ).encode()
            + audio
            + f"\r\n--{boundary}--\r\n".encode()
        )
        request = urllib.request.Request(  # noqa: S310 - the voice service's address
            f"{DEEPINFRA}/inference/openai/whisper-large-v3",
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
            label="DeepInfra API key",
            description=(
                "The text or the sound leaves this computer for DeepInfra, which charges "
                "about a dollar per million characters for reading aloud and a fraction of a "
                "cent a minute for writing down. From deepinfra.com → Dashboard → API keys."
            ),
            secret=True,
            order=10,
        )
    )

    engine = DeepInfraVoice()
    plugin.contribute(VOICE_ENGINES, engine)

    def update() -> None:
        engine._key = plugin.value(key)  # noqa: SLF001 - setup updates its own engine

    update()
    plugin.watch(key, lambda _value, _device: update())

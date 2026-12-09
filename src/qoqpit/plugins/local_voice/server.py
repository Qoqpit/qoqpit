"""The local voice's server, run by the Python the plugin installs (install.py), never by
Qoqpit's: Cohere Transcribe 2 Nano writes down what is said and Wilga reads aloud, on
this computer's processor, as in the Ona cockpit. It answers on 127.0.0.1 only, at the
port given first, and ends when the process given second, the kernel, is gone.

- `GET /` gives `{"ok": true, "loaded": [...]}`, the models loaded so far.
- `POST /transcribe`, with a recording (WAV, WebM, Ogg, MP4) as the body and its language
  in `X-Language`, gives `{"text": ...}`.
- `POST /speak`, with `{"text", "language", "voice"}`, gives a WAV recording.

Each model loads on its first use and stays, behind a lock of its own, so that writing
down what is said never waits behind reading aloud.
"""

import io
import json
import os
import sys
import threading
import time
import wave
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TRANSCRIBER = "CohereLabs/cohere-transcribe-2.0-nano"
WILGA_REVISION = "e47fb9189cba29faa50f054d15535e7067fcd0d8"
"""Wilga's weights 0.2.1, the last under Apache-2.0 and the first with named voices; the
package is wilga 0.2.0, since 0.3.0 changed to a non-commercial licence."""
VOICES = {"pl": ("jerzy", "dorota"), "en": ("james", "emma")}
"""Each language's voices, the man's first, which is the default."""
MODELS = ("transcriber", *VOICES)
RATE = 16000
SHORTEST = RATE // 10
"""Samples below which a recording holds no words."""
THREADS = 4
WATCH = 2.0
"""Seconds between looks at whether the kernel still runs."""


class Voice:
    """The models, each loaded once behind its own lock, and what is done with them."""

    def __init__(self) -> None:
        self.kept: dict[str, Any] = {}
        self.locks = {name: threading.Lock() for name in MODELS}

    def loaded(self) -> list[str]:
        return sorted(self.kept)

    def using[T](self, name: str, work: Callable[[Any], T]) -> T:
        with self.locks[name]:
            if name not in self.kept:
                self.kept[name] = self.load(name)
            return work(self.kept[name])

    def transcribe(self, data: bytes, language: str) -> str:
        return self.using("transcriber", lambda model: self.write_down(model, data, language))

    def speak(self, text: str, language: str, voice: str | None) -> bytes:
        language = language if language in VOICES else "pl"
        chosen = voice if voice in VOICES[language] else VOICES[language][0]
        return self.using(language, lambda model: self.read(model, text, chosen))

    def load(self, name: str) -> Any:
        if name == "transcriber":
            import torch  # noqa: PLC0415 - loaded on first use, as the model is
            from transformers import (  # noqa: PLC0415 - loaded on first use, as the model is
                AutoModelForSpeechSeq2Seq,
                AutoProcessor,
            )

            torch.set_num_threads(THREADS)
            processor = AutoProcessor.from_pretrained(TRANSCRIBER)
            model = AutoModelForSpeechSeq2Seq.from_pretrained(TRANSCRIBER, dtype=torch.float32)
            return processor, model.eval()
        import wilga  # noqa: PLC0415 - loaded on first use, as the model is

        return wilga.Wilga(name, revision=WILGA_REVISION, threads=THREADS)

    def write_down(self, model: Any, data: bytes, language: str) -> str:
        import torch  # noqa: PLC0415 - loaded on first use, as the model is

        audio = samples(data)
        if len(audio) < SHORTEST:
            return ""
        processor, transcriber = model
        inputs = processor.apply_transcription_request(
            audio, language=language or None, transcript_mode="clean"
        ).to("cpu", dtype=transcriber.dtype)
        with torch.inference_mode():
            out = transcriber.generate(**inputs)
        chunks = inputs["audio_chunk_index"]
        return str(processor.decode(out, skip_special_tokens=True, audio_chunk_index=chunks)[0])

    def read(self, model: Any, text: str, voice: str) -> bytes:
        import numpy as np  # noqa: PLC0415 - in the voice's own Python only

        audio = model.speak(text, voice=voice)
        return wav((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(), model.sample_rate)


def samples(data: bytes) -> Any:
    """Any recording a browser makes as 16 kHz mono floats."""
    import av  # noqa: PLC0415 - in the voice's own Python only
    import numpy as np  # noqa: PLC0415 - in the voice's own Python only

    parts = []
    with av.open(io.BytesIO(data)) as container:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
        for frame in container.decode(audio=0):
            parts += [each.to_ndarray().reshape(-1) for each in resampler.resample(frame)]
        parts += [each.to_ndarray().reshape(-1) for each in resampler.resample(None)]
    return np.concatenate(parts) if parts else np.zeros(0, np.float32)


def wav(pcm: bytes, rate: int) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(rate)
        sound.writeframes(pcm)
    return out.getvalue()


def handler(voice: Voice) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the standard library's signature
            pass

        def answer(self, status: int, data: object, kind: str = "application/json") -> None:
            body = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            self.answer(200, {"ok": True, "loaded": voice.loaded()})

        def do_POST(self) -> None:
            sent = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            try:
                if self.path == "/transcribe":
                    language = self.headers.get("X-Language", "")
                    self.answer(200, {"text": voice.transcribe(sent, language).strip()})
                elif self.path == "/speak":
                    asked = json.loads(sent or b"{}")
                    text, language = asked.get("text", ""), asked.get("language", "pl")
                    self.answer(200, voice.speak(text, language, asked.get("voice")), "audio/wav")
                else:
                    self.answer(404, {"error": "Not found"})
            except Exception as error:  # noqa: BLE001 - the reason goes back to the kernel
                self.answer(500, {"error": f"{type(error).__name__}: {error}"})

    return Handler


def serve(voice: Voice, port: int, parent: int | None) -> None:
    """Answer on 127.0.0.1 at `port` until the process `parent` is gone."""
    server = ThreadingHTTPServer(("127.0.0.1", port), handler(voice))
    server.daemon_threads = True

    def watch() -> None:
        while os.getppid() == parent:
            time.sleep(WATCH)
        server.shutdown()

    if parent is not None:
        threading.Thread(target=watch, daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    serve(Voice(), int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else None)  # noqa: PLR2004 - the port, then the kernel's process

"""A stand-in for the local voice's models, run by the stand-in Python of
tests/local_voice.py in the place of the voice's own: the real server of server.py, given
first, whose models read every part as a tenth of a second of silence and hear the same
words in each language. Each part read and each recording heard is written to the
standard output, the voice's server.log, as a line of JSON."""

import importlib.util
import json
import sys
from typing import Any


def say(record: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


HEARD = {"pl": "Dzień dobry z lokalnego głosu.", "en": "Hello from the local voice."}

spec = importlib.util.spec_from_file_location("server", sys.argv[1])
if spec is None or spec.loader is None:
    raise SystemExit(f"no server at {sys.argv[1]}")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class StandIn(server.Voice):  # type: ignore[misc, name-defined] # the server's class, of a module loaded by path
    def load(self, name: str) -> str:
        say({"loaded": name})
        return name

    def write_down(self, model: Any, data: bytes, language: str) -> str:  # noqa: ARG002 - the stand-in's model is its name
        say({"heard": len(data), "language": language})
        return str(HEARD.get(language, HEARD["en"]))

    def read(self, model: Any, text: str, voice: str) -> bytes:
        say({"read": text, "language": model, "voice": voice})
        return bytes(server.wav(b"\0\0" * 1600, 16000))


say({"started": int(sys.argv[2])})
server.serve(StandIn(), int(sys.argv[2]), int(sys.argv[3]))

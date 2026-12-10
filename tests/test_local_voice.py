"""The local voice plugin with stand-ins for what it installs (tests/local_voice.py): its
server's locks, one per model; its install in the background on first use, said in its
state; reading aloud in the voice and language asked and writing down; an install again
after its folder is removed; a broken install never taking the place of the voice in use;
and its server stopped with the kernel."""

import base64
import json
import os
import shutil
import threading
import time
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.voice_engines import VOICE_ENGINES
from qoqpit.plugins.local_voice import server
from qoqpit.plugins.local_voice.install import MARK, RECIPE
from qoqpit.testing.voice_engines import silence
from tests.kernel import free_port
from tests.local_voice import StandIns, stand_ins

WAIT = 20.0


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def given(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StandIns:
    made = stand_ins(tmp_path)
    monkeypatch.setenv("QOQPIT_VOICE_HOME", str(made.home))
    monkeypatch.setenv("PATH", f"{made.bin}{os.pathsep}{os.environ['PATH']}")
    return made


class Slow(server.Voice):
    """Models that answer at once, but read aloud only once `go` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.go = threading.Event()
        self.reading = threading.Event()

    def load(self, name: str) -> str:
        return name

    def write_down(self, model: Any, data: bytes, language: str) -> str:  # noqa: ARG002 - the stand-in's model is its name
        return f"heard {language}"

    def read(self, model: Any, text: str, voice: str) -> bytes:  # noqa: ARG002 - the stand-in's model is its name
        self.reading.set()
        self.go.wait(WAIT)
        return server.wav(b"\0\0" * 160, 16000)


@pytest.fixture
def slow() -> Iterator[tuple[Slow, int]]:
    voice, port = Slow(), free_port()
    serving = ThreadingHTTPServer(("127.0.0.1", port), server.handler(voice))
    serving.daemon_threads = True
    threading.Thread(target=serving.serve_forever, daemon=True).start()
    yield voice, port
    voice.go.set()
    serving.shutdown()
    serving.server_close()


def post(port: int, path: str, body: bytes, headers: dict[str, str]) -> bytes:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", body, headers)
    with urllib.request.urlopen(request, timeout=WAIT) as answer:
        return bytes(answer.read())


def test_writing_down_never_waits_behind_reading_aloud(slow: tuple[Slow, int]) -> None:
    voice, port = slow
    spoken: list[bytes] = []
    body = json.dumps({"text": "Długa odpowiedź.", "language": "pl", "voice": "dorota"}).encode()
    reading = threading.Thread(target=lambda: spoken.append(post(port, "/speak", body, {})))
    reading.start()
    assert voice.reading.wait(WAIT)
    started = time.monotonic()
    heard = post(port, "/transcribe", silence(), {"X-Language": "en"})
    took = time.monotonic() - started
    voice.go.set()
    reading.join(WAIT)

    assert json.loads(heard) == {"text": "heard en"}
    assert took < 2
    assert spoken
    assert spoken[0].startswith(b"RIFF")
    assert set(voice.locks) == {"transcriber", "pl", "en"}


def server_of(kernel: Kernel) -> Any:
    """The process of the local voice's server, from the engine the kernel loaded."""
    return vars(kernel.contributions.of(VOICE_ENGINES)["local"].implementation)["process"]


async def listed(kernel: Kernel) -> dict[str, Any]:
    engines = (await kernel.call("kernel.voiceEngines.list"))["engines"]
    found: dict[str, Any] = next(each for each in engines if each["id"] == "local")
    return found


async def settled(kernel: Kernel) -> dict[str, Any]:
    with anyio.fail_after(WAIT):
        while "being installed" in str((found := await listed(kernel))["state"]):  # noqa: ASYNC110 - the install sets no event the test can see
            await anyio.sleep(0.05)
    return found


@pytest.mark.anyio
async def test_it_is_installed_in_the_background_on_first_use_then_reads_and_writes_down(
    given: StandIns, tmp_path: Path
) -> None:
    given.hold.touch()
    kernel = Kernel(tmp_path / "data")
    async with kernel.running():
        before = await listed(kernel)
        await kernel.call("kernel.voiceEngines.prepare", {"engine": "local"})
        installing = (await listed(kernel))["state"]
        given.hold.unlink()
        ready = await settled(kernel)
        speak = {"engine": "local", "text": "Dzień dobry.", "language": "pl", "voice": "dorota"}
        polish = await kernel.call("kernel.voiceEngines.speak", speak)
        english = await kernel.call(
            "kernel.voiceEngines.speak", {"engine": "local", "text": "Hi.", "language": "en"}
        )
        audio = {"engine": "local", "audio": base64.b64encode(silence()).decode(), "language": "pl"}
        heard = await kernel.call("kernel.voiceEngines.transcribe", audio)
        process = server_of(kernel)
        assert process is not None
    assert before["name"] == "Local"
    assert "not installed on this computer yet" in before["state"]
    assert [(v["id"], v["gender"]) for v in before["voices"]] == [
        ("jerzy", "man"),
        ("dorota", "woman"),
        ("james", "man"),
        ("emma", "woman"),
    ]
    assert "being installed in the background" in installing
    assert ready["state"] is None
    assert base64.b64decode(polish["audio"]).startswith(b"RIFF")
    assert english["type"] == "audio/wav"
    assert heard == {"text": "Dzień dobry z lokalnego głosu."}
    reads = [(line["language"], line["voice"]) for line in given.log() if "read" in line]
    assert reads == [("pl", "dorota"), ("en", "james")]
    assert (given.home / "venv" / MARK).read_text() == RECIPE
    assert not (given.home / "venv.new").exists()
    assert process.returncode is not None


@pytest.mark.anyio
async def test_a_broken_install_keeps_the_old_voice_and_a_removed_one_is_installed_again(
    given: StandIns, tmp_path: Path
) -> None:
    given.install(recipe="an older recipe")
    given.broken.touch()
    kernel = Kernel(tmp_path / "data")
    async with kernel.running():
        older = (await listed(kernel))["state"]
        await kernel.call("kernel.voiceEngines.prepare", {"engine": "local"})
        failed = (await settled(kernel))["state"]
        kept = (given.home / "venv" / MARK).read_text()
        given.broken.unlink()
        await kernel.call("kernel.voiceEngines.prepare", {"engine": "local"})
        mended = (await settled(kernel))["state"]
        shutil.rmtree(given.home / "venv")
        removed = (await listed(kernel))["state"]
        refused = await refusal(kernel)
        again = (await settled(kernel))["state"]

    assert "not installed on this computer yet" in older
    assert failed == (
        "The local voice could not be installed: it could not import them: no output. "
        "Choose it again to retry."
    )
    assert kept == "an older recipe"
    assert mended is None
    assert "not installed on this computer yet" in removed
    assert "being installed in the background" in refused
    assert again is None
    assert given.python.exists()


async def refusal(kernel: Kernel) -> str:
    """Why reading aloud is refused: the first use of a voice not installed starts its
    install."""
    speak = {"engine": "local", "text": "Hi.", "language": "en"}
    try:
        await kernel.call("kernel.voiceEngines.speak", speak)
    except RpcError as error:
        return str(error.data["reason"])
    raise AssertionError("reading aloud was not refused")

"""The Local voice engine: Wilga reads aloud and Cohere Transcribe 2 Nano writes down, on
this computer, through the server of server.py run by the voice's own Python (install.py).

Its first use installs that Python in the background, which `state` says meanwhile; once
installed it stays across restarts, and it is installed again when its folder is gone or
was made by another recipe. The server starts on the first part read or phrase written
down, on a free port of 127.0.0.1, and stops with the plugin and the kernel.
"""

import json
import logging
import os
import signal
import socket
import subprocess
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import anyio
import anyio.to_thread

from qoqpit.plugin_api import EngineVoice, VoiceEngineError, VoiceLanguage

from .install import Folder, InstallError, install

if TYPE_CHECKING:
    from anyio.abc import Process

log = logging.getLogger(__name__)
SERVER = Path(__file__).with_name("server.py")
VOICES = (
    EngineVoice(id="jerzy", name="Jerzy (man)", language="pl", is_default=True),
    EngineVoice(id="dorota", name="Dorota (woman)", language="pl"),
    EngineVoice(id="james", name="James (man)", language="en", is_default=True),
    EngineVoice(id="emma", name="Emma (woman)", language="en"),
)
SIZE = "about 2.5 GB"
STARTING = 60.0
"""Seconds the server has to answer after it starts; its models load later, on first use."""
WORK = 300.0
"""Seconds one part or one phrase may take, the first load of a model included."""
ENDING = 5.0
Stage = Literal["missing", "installing", "failed", "installed"]


class LocalVoice:
    id = "local"
    name = "Local"
    speaks = True
    listens = True

    def __init__(self, folder: Folder, base: Mapping[str, str]) -> None:
        self.folder, self.base = folder, base
        self.stage: Stage = "installed" if folder.installed() else "missing"
        self.reason = ""
        self.wanted: anyio.Event | None = None
        self.process: Process | None = None
        self.port = 0
        self.starting: anyio.Lock | None = None

    def state(self) -> str | None:
        if self.stage == "installed" and not self.folder.installed():
            self.stage = "missing"
        if self.stage == "missing":
            return (
                f"The local voice is not installed on this computer yet: choosing it installs "
                f"it in the background, {SIZE}, which takes a few minutes."
            )
        if self.stage == "installing":
            return (
                f"The local voice is being installed in the background ({SIZE}, a few "
                f"minutes); until it is ready the browser's voice is used."
            )
        if self.stage == "failed":
            return (
                f"The local voice could not be installed: {self.reason}. Choose it again to retry."
            )
        return None

    def voices(self) -> Sequence[EngineVoice]:
        return VOICES

    async def prepare(self) -> None:
        self.state()
        if self.stage in ("missing", "failed"):
            self.stage = "installing"
            if self.wanted is not None:
                self.wanted.set()

    async def run(self) -> None:
        """The plugin's background job: install the voice each time it is wanted."""
        while True:
            if self.stage != "installing":
                self.wanted = anyio.Event()
                await self.wanted.wait()
                continue
            try:
                await install(self.folder, self.base)
            except InstallError as error:
                self.stage, self.reason = "failed", str(error)
                log.warning("the local voice could not be installed: %s", error)
            else:
                self.stage = "installed"

    async def speak(self, text: str, language: VoiceLanguage, voice: str | None) -> bytes:
        body = json.dumps({"text": text, "language": language, "voice": voice}).encode()
        return await self.ask("/speak", body, {"Content-Type": "application/json"})

    async def transcribe(self, audio: bytes, language: VoiceLanguage) -> str:
        answer = await self.ask("/transcribe", audio, {"X-Language": language})
        return str(json.loads(answer).get("text", ""))

    def templates(self) -> Sequence["VoiceTemplate"]:  # noqa: F821 - VoiceTemplate is imported at runtime
        return ()

    async def copy(self, name: str, audio: bytes) -> "EngineVoice":  # noqa: ARG002 - stub
        raise VoiceEngineError("The local voice does not make custom voices.")

    async def rename(self, voice: str, name: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("The local voice cannot rename voices.")

    async def remove(self, voice: str) -> None:  # noqa: ARG002 - stub
        raise VoiceEngineError("The local voice cannot remove voices.")

    async def ask(self, path: str, body: bytes, headers: dict[str, str]) -> bytes:
        await self.prepare()
        reason = self.state()
        if reason is not None:
            raise VoiceEngineError(reason)
        port = await self.started()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", data=body, headers=headers, method="POST"
        )
        try:
            return await anyio.to_thread.run_sync(_send, request, abandon_on_cancel=True)
        except urllib.error.HTTPError as error:
            said = json.loads(error.read() or b"{}").get("error", error.reason)
            raise VoiceEngineError(f"The local voice failed: {said}") from error
        except OSError as error:
            raise VoiceEngineError(f"The local voice did not answer: {error}") from error

    async def started(self) -> int:
        """The port of the running server, started first if it is not running."""
        if self.starting is None:
            self.starting = anyio.Lock()
        async with self.starting:
            if self.process is not None and self.process.returncode is None:
                return self.port
            self.port = _free_port()
            command = [str(self.folder.python), str(SERVER), str(self.port), str(os.getpid())]
            with (self.folder.root / "server.log").open("ab") as written:
                self.process = await anyio.open_process(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=written,
                    stderr=written,
                    env=self.folder.environment(self.base),
                    start_new_session=True,
                )
            with anyio.move_on_after(STARTING):
                while self.process.returncode is None:
                    if await anyio.to_thread.run_sync(_answers, self.port):
                        return self.port
                    await anyio.sleep(0.2)
            await self.stop()
            raise VoiceEngineError("The local voice's server did not start; see server.log")

    async def stop(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        if process.returncode is None:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            with anyio.move_on_after(ENDING):
                await process.wait()
                return
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        await process.wait()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _answers(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as answer:
            return bool(json.loads(answer.read()).get("ok"))
    except (OSError, ValueError):
        return False


def _send(request: urllib.request.Request) -> bytes:
    with urllib.request.urlopen(request, timeout=WORK) as answer:  # noqa: S310 - the voice's own server on 127.0.0.1
        return bytes(answer.read())

"""Every voice engine runs the same contract suite: the fake, and the local voice with a
stand-in for its models."""

import os
from collections.abc import AsyncIterator
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.voice_engines import VOICE_ENGINES, VoiceEngine
from qoqpit.plugins.local_voice.engine import LocalVoice
from qoqpit.plugins.local_voice.install import Folder
from qoqpit.testing.voice_engines import FakeVoiceEngine, VoiceEngineContract
from tests.local_voice import stand_ins
from tests.plugin_folders import write_guide_examples


class TestFakeVoiceEngine(VoiceEngineContract):
    @pytest.fixture
    def engine(self) -> VoiceEngine:
        return FakeVoiceEngine()


class TestLocalVoice(VoiceEngineContract):
    @pytest.fixture
    async def engine(self, tmp_path: Path, anyio_backend: str) -> AsyncIterator[VoiceEngine]:  # noqa: ARG002 - its server runs in the test's event loop
        given = stand_ins(tmp_path)
        given.install()
        engine = LocalVoice(Folder(given.home), dict(os.environ))
        yield engine
        await engine.stop()


class TestTheGuidesVoiceEngine(VoiceEngineContract):
    """A real engine made by following only docs/plugins.md."""

    @pytest.fixture
    def kernel(self, tmp_path: Path) -> Kernel:
        write_guide_examples(tmp_path / "plugins")
        kernel = Kernel(tmp_path)
        anyio.run(kernel.start)
        return kernel

    @pytest.fixture
    def engine(self, kernel: Kernel) -> VoiceEngine:
        return kernel.contributions.of(VOICE_ENGINES)["quiet"].implementation

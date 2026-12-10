"""Play the harness contract through the Codex stand-in."""

from pathlib import Path

import pytest

from qoqpit.kernel.harnesses import Harness, LoginTransfer
from qoqpit.kernel.places import Place
from qoqpit.testing.harnesses import Drive
from tests.builtin_harnesses import BuiltInHarnessContract
from tests.codex import CodexDriver, CodexPlace, codex
from tests.codex_login import LOCAL_TOKENS, auth, write_auth
from tests.codex_stand_in_exec import events, lines


class TestCodex(BuiltInHarnessContract):
    @pytest.fixture
    def harness(self) -> Harness:
        return codex()

    @pytest.fixture
    def login_signal(self) -> LoginTransfer:
        content = auth(LOCAL_TOKENS)
        write_auth(Path.home(), content)
        return LoginTransfer(files={"auth.json": content})

    @pytest.fixture
    def place(self) -> Place:
        return CodexPlace()

    @pytest.fixture
    def question_answered(self) -> bytes:
        return lines(events("Release planning")).encode()

    @pytest.fixture
    def side_work_told(self) -> frozenset[str]:
        """A compaction, but no work in the background, whose end Codex is not known to record."""
        return frozenset({"compaction"})

    @pytest.fixture
    def drive(self, harness: Harness, place: Place) -> Drive:  # noqa: ARG002 - the driver knows the place only
        assert isinstance(place, CodexPlace)
        return lambda running: CodexDriver(place, running)

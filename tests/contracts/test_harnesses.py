"""Every harness runs the same contract suite."""

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import (
    HARNESSES,
    Capabilities,
    Harness,
    Login,
    LoginTransfer,
    Running,
    Usage,
)
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_copying import CopyingFakeHarness
from qoqpit.testing.fake_harness import (
    Asks,
    AsksPermission,
    Calls,
    Ends,
    FakeHarness,
    FakeSession,
    Finishes,
    Interrupted,
    Returns,
    Says,
    Step,
    Takes,
)
from qoqpit.testing.harness_copies import HarnessCopiesContract
from qoqpit.testing.harness_questions import FAKE_ONE_SHOT, answered
from qoqpit.testing.harnesses import Drive, HarnessContract
from qoqpit.testing.places import FakePlace
from tests.plugin_folders import HARNESS_GUIDE, write_guide_examples

ESCAPE = b"\x1b"


class FakeDriver:
    def __init__(self, session: FakeSession, running: Running) -> None:
        self.session, self.running = session, running

    async def play(self, *steps: Step) -> None:
        self.session.play(*steps)

    async def instructions(self) -> str:
        return self.running.launch.environment.get("FAKE_INSTRUCTIONS", "")

    async def received(self) -> list[str]:
        return self.session.received

    async def stops(self) -> int:
        return self.session.stops


def fake_drive(harness: Harness) -> Drive:
    assert isinstance(harness, FakeHarness)
    return lambda running: FakeDriver(harness.session(running.session), running)


class TestFakeHarness(HarnessContract):
    """With no terminal, as an agent behind a control protocol."""

    @pytest.fixture
    def harness(self) -> Harness:
        return FakeHarness()

    @pytest.fixture
    def drive(self, harness: Harness, place: Place) -> Drive:  # noqa: ARG002 - the fake plays on itself
        return fake_drive(harness)


class TestCopyingFakeHarness(HarnessCopiesContract):
    """The fake that copies its conversations, for side chats' tests."""

    @pytest.fixture
    def harness(self) -> Harness:
        return CopyingFakeHarness()

    @pytest.fixture
    def place(self) -> Place:
        return FakePlace()

    @pytest.fixture
    def drive(self, harness: Harness) -> Drive:
        return fake_drive(harness)


class TestFakeHarnessInATerminal(HarnessContract):
    """With a terminal and without resume, its own reports or models; it can be asked a
    question."""

    @pytest.fixture
    def harness(self) -> Harness:
        capabilities = Capabilities(
            terminal=True, resume=False, reports_state=False, one_shot=FAKE_ONE_SHOT
        )
        login = Login(("true",), self.login_data)
        return FakeHarness("fake-terminal", "Fake in a terminal", capabilities, login=login)

    @pytest.fixture
    def login_signal(self) -> LoginTransfer:
        return self.login_data()

    @pytest.fixture
    def question_answered(self) -> bytes:
        return answered("Release planning")

    @staticmethod
    def login_data() -> LoginTransfer:
        return LoginTransfer(
            {"FAKE_LOGIN": "invented-contract-login", "FAKE_FILE": "{files}/credential"},
            {"credential": b"invented-file-login"},
        )

    @pytest.fixture
    def drive(self, harness: Harness, place: Place) -> Drive:  # noqa: ARG002 - the fake plays on itself
        return fake_drive(harness)


def said(usage: Usage) -> dict[str, Any]:
    counts = asdict(usage)
    return {"reply": counts.pop("reply"), "usage": counts}


def tool_call(tool: str, text: str, call: str, usage: Usage) -> dict[str, Any]:
    return {"type": "tool-call", "tool": tool, "text": text, "call": call, **said(usage)}


def log_lines(step: Step) -> list[dict[str, Any]]:
    """What log-agent writes to its log for a step."""
    lines: list[dict[str, Any]]
    match step:
        case Takes(text):
            lines = [{"type": "person", "text": text}]
        case Says(text, usage) | Asks(text, usage):
            lines = [{"type": "assistant", "text": text, **said(usage)}]
        case Calls(tool, text, call, usage):
            lines = [tool_call(tool, text, call, usage)]
        case AsksPermission(tool, text, call, usage):
            lines = [tool_call(tool, text, call, usage), {"type": "permission"}]
        case Returns(call, output, error):
            lines = [{"type": "tool-result", "text": output, "call": call, "error": error}]
        case Finishes() | Interrupted():
            lines = [{"type": "idle"}]
        case Ends():
            lines = [{"type": "ended"}]
        case _:
            lines = []
    return lines


class LogDriver:
    """Plays log-agent in a fake place: writes its log, and reads what was typed into its
    terminal. A message typed while it works is noted in the log as queued first."""

    def __init__(self, place: FakePlace, running: Running) -> None:
        conversation = running.launch.conversation or running.session
        self.place = place
        self.command = list(running.launch.command)
        self.log = f"{running.launch.folder}/.log-agent/{conversation}.jsonl"
        self.terminal = running.terminal or running.session
        self.working = False
        self.seen = 0

    async def play(self, *steps: Step) -> None:
        received = await self.received()
        for text in received[self.seen :] if self.working else []:
            self.write({"type": "queued", "text": text})
        self.seen = len(received)
        for step in steps:
            for line in log_lines(step):
                self.write(line)
            self.working = isinstance(step, Takes | Says | Asks | Calls | Returns)

    def write(self, line: dict[str, Any]) -> None:
        line = {"id": uuid4().hex, "at": datetime.now(UTC).isoformat(), **line}
        self.place.append_file(self.log, json.dumps(line).encode() + b"\n")

    def screen(self) -> bytes:
        return bytes(self.place.terminals_by_name[self.terminal].screen)

    async def instructions(self) -> str:
        path = self.command[self.command.index("--instructions") + 1]
        return (await self.place.read_file(path)).decode()

    async def received(self) -> list[str]:
        typed = self.screen().replace(ESCAPE, b"").decode()
        return [line for line in typed.split("\r\n") if line]

    async def stops(self) -> int:
        return self.screen().count(ESCAPE)


class TestTheGuidesHarness(HarnessContract):
    """A harness that reads a place, made by following only docs/harnesses.md."""

    @pytest.fixture
    def harness(self, tmp_path: Path) -> Harness:
        write_guide_examples(tmp_path / "plugins", HARNESS_GUIDE)
        kernel = Kernel(tmp_path)
        anyio.run(kernel.start)
        return kernel.contributions.of(HARNESSES)["log-agent"].implementation

    @pytest.fixture
    def drive(self, harness: Harness, place: Place) -> Drive:  # noqa: ARG002 - the driver knows the log's place only
        assert isinstance(place, FakePlace)
        return lambda running: LogDriver(place, running)

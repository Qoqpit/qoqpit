"""Run the usual CLI with private native-history fixtures and a shorter copy delay."""

import json
import os
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from qoqpit.kernel import data_copy, server
from qoqpit.kernel.cli import main
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, HarnessError, Launch, LaunchRequest, Running, Usage
from qoqpit.kernel.native_history import NativeConversation
from qoqpit.kernel.places import PLACES, Place
from qoqpit.kernel.plugins import BUILT_IN, Plugins
from qoqpit.testing.fake_harness import (
    CAPABILITIES,
    FakeHarness,
    FakeSession,
    Finishes,
    Says,
    Takes,
)
from qoqpit.testing.places import FakePlace
from tests.native_memory import KEPT, REMEMBER


class DiskAgent(FakeHarness):
    def __init__(self) -> None:
        super().__init__("native-fixture", capabilities=replace(CAPABILITIES, terminal=True))
        self.root = Path.home() / "native-fixture"
        self.following: dict[str, FakeSession] = {}

    async def launch(self, request: LaunchRequest, place: Place) -> Launch:
        launch = await super().launch(request, place)
        self.root.mkdir(exist_ok=True)
        with (self.root / "launches.jsonl").open("a") as log:
            print(
                json.dumps({"conversation": launch.conversation, "resume": request.resume}),
                file=log,
            )
        return launch

    @asynccontextmanager
    async def open(
        self,
        running: Running,
        place: Place,  # noqa: ARG002 - this stand-in uses its own private HOME
    ) -> AsyncIterator[FakeSession]:
        conversation = running.launch.conversation
        assert conversation is not None
        if conversation not in self.following:
            session = FakeSession(
                running.session, conversation, lambda text: self.reply(conversation, text)
            )
            path = self.root / f"{conversation}.json"
            if path.is_file():
                for index, (question, answer) in enumerate(json.loads(path.read_bytes())["turns"]):
                    session.play(
                        Takes(question),
                        Says(answer, Usage(f"history-{index}", "fake-small", 3, 0, 0, 2)),
                        Finishes(),
                    )
            self.following[conversation] = session
        yield self.following[conversation]

    def reply(self, conversation: str, text: str) -> list[Says | Finishes]:
        path = self.root / f"{conversation}.json"
        record: dict[str, Any]
        if text == REMEMBER:
            record = {"conversation": conversation, "marker": uuid4().hex, "turns": []}
            answer = KEPT
        else:
            record = json.loads(path.read_bytes())
            assert record["conversation"] == conversation
            answer = record["marker"]
        record["turns"].append([text, answer])
        path.write_text(json.dumps(record))
        return [Says(answer, Usage(uuid4().hex, "fake-small", 3, 0, 0, 2)), Finishes()]


class DiskHarness(DiskAgent):
    async def export_history(
        self,
        conversation: NativeConversation,
        place: Place,  # noqa: ARG002 - this stand-in uses its own private HOME
    ) -> Mapping[str, bytes]:
        path = self.root / f"{conversation.conversation}.json"
        return {"history.json": path.read_bytes()} if path.is_file() else {}

    async def import_history(
        self,
        conversation: NativeConversation,
        place: Place,  # noqa: ARG002 - this stand-in uses its own private HOME
        files: Mapping[str, bytes],
    ) -> None:
        path = self.root / f"{conversation.conversation}.json"
        if path.is_file():
            content = path.read_bytes()
        elif "history.json" in files:
            content = files["history.json"]
        else:
            raise HarnessError("the native conversation history is missing")
        if json.loads(content)["conversation"] != conversation.conversation:
            raise HarnessError("the native history belongs to another conversation")
        if not path.exists():
            path.parent.mkdir(exist_ok=True)
            with path.open("xb") as file:
                file.write(content)


def fixture_kernel(data: Path | None = None) -> Kernel:
    kernel = Kernel(data)
    if data is not None:
        harness = os.environ.get("QOQPIT_NATIVE_HARNESS", "native-fixture")
        if harness == "native-fixture":
            only = {"git-copy", "endpoint_source"}
            agent = (
                DiskAgent() if os.environ.get("QOQPIT_NATIVE_HISTORY") == "False" else DiskHarness()
            )
            kernel.contributions.add(HARNESSES, "native-fixture", agent)
            kernel.contributions.add(PLACES, "native-fixture", FakePlace("native-fixture"))
        else:
            place = os.environ.get("QOQPIT_NATIVE_PLACE", "local-place")
            only = {"git-copy", "endpoint_source", harness, place}
        kernel.plugins = Plugins(kernel, [(BUILT_IN, True)], only=only)

    return kernel


if __name__ == "__main__":
    with patch.object(server, "Kernel", fixture_kernel), patch.object(data_copy, "DELAY", 0.2):
        sys.exit(main(sys.argv[1:]))

"""The Analyst kind: listed ready with its reference files, and a flow chart a note takes."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.note_content import problems
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.sessions import create, running

pytestmark = pytest.mark.anyio

FOLDER = BUILT_IN / "analyst" / "agents" / "issue-analyst"


async def test_the_analyst_is_offered_with_the_files_its_instructions_name() -> None:
    kernel = Kernel()
    async with kernel.running():
        kind = await kernel.call("kernel.agentKinds.get", {"id": "issue-analyst"})

    assert (kind["plugin"], kind["state"]) == ("analyst", "ready")
    for name in kind["files"]:
        assert any(
            f"`{name}`" in path.read_text() or name in path.read_text()
            for path in FOLDER.glob("*.md")
        )


def test_the_flow_chart_is_written_as_a_note_takes_it(tmp_path: Path) -> None:
    items = tmp_path / "items.json"
    at = "2026-01-01T10:00:00+00:00"
    items.write_text(json.dumps({"1": [[at, at, None, None, None], [at, at, at, at, None]]}))

    command = [sys.executable, str(FOLDER / "flow.py"), "--items", str(items), "1:Area"]
    written = subprocess.run(command, capture_output=True, text=True, check=True).stdout

    assert problems(written) == []
    assert "Merged 1" in written
    assert "In progress 1" in written


async def test_a_new_analyst_is_given_its_opening_message() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel, kind="issue-analyst")

    (first, *_) = harness.session(session["id"]).received
    assert first.startswith("Let's start.")

"""The claude-code plugin on the local place, in the test's own tmux, with a stand-in for
Claude Code (`tests/claude_stand_in.py`) and a home of the test's own."""

import hashlib
import json
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.harnesses import Harness, LaunchRequest, Running
from qoqpit.kernel.places import Place
from qoqpit.testing.harnesses import take, until
from tests.claude_code import claude_code
from tests.places import kernel_place, own_tmux

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]
STAND_IN = Path(__file__).parent / "claude_stand_in.py"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class Machine:
    home: Path
    data: Path
    work: Path

    @property
    def settings(self) -> Path:
        return self.home / ".claude" / "settings.json"

    def digest(self) -> str:
        return hashlib.sha256(self.settings.read_bytes()).hexdigest()


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Machine]:
    home, work, programs = tmp_path / "home", tmp_path / "work", tmp_path / "bin"
    for folder in (home / ".claude", work, programs):
        folder.mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text('{\n  "env": {"KEEP": "1"}\n}\n')
    trusted = {"projects": {str(work): {"hasTrustDialogAccepted": True}}}
    (home / ".claude.json").write_text(json.dumps(trusted))
    claude = programs / "claude"
    claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{STAND_IN}" "$@"\n')
    claude.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    with own_tmux(tmp_path / "data"):
        yield Machine(home, tmp_path / "data", work)


async def started(harness: Harness, place: Place, request: LaunchRequest) -> Running:
    launch = await harness.launch(request, place)
    await place.start(launch.terminal(request.session))
    return Running(request.session, launch, request.session)


async def test_a_session_runs_answers_and_is_followed_again_leaving_the_settings(
    machine: Machine,
) -> None:
    before = machine.digest()
    harness, place = claude_code(start=10), await kernel_place(machine.data)
    running = await started(harness, place, LaunchRequest("s1", str(machine.work)))

    async with harness.open(running, place) as session:
        assert await session.send("Hello") == "delivered"
        assert [e.text for e in await take(session.events(), 2)] == ["Hello", "Echo: Hello"]
        await until(session, "idle")
        assert await session.send("one\ntwo") == "delivered"
        events = await take(session.events(), 4)
        assert [e.text for e in events][2:] == ["one\ntwo", "Echo: one\ntwo"]
        await until(session, "idle")

    async with claude_code().open(running, place) as again:
        assert await take(again.events(), 4) == events
        assert [u.reply for u in await again.usage()] == ["msg_0", "msg_1"]
        with anyio.fail_after(10):
            await again.end()
        assert (await again.state()).activity == "ended"
    assert machine.digest() == before
    await place.end("s1")


async def test_an_untrusted_folder_waits_for_the_person_and_nothing_answers_it(
    machine: Machine,
) -> None:
    before = machine.digest()
    new = machine.work.parent / "new"
    new.mkdir()
    harness, place = claude_code(start=0.5), await kernel_place(machine.data)
    running = await started(harness, place, LaunchRequest("s2", str(new)))

    async with harness.open(running, place) as session:
        with anyio.fail_after(10):
            await until(session, "waiting", "permission")
        assert await session.send("Hello") == "queued"

    state = Path(running.launch.command[4]).parent / "state.jsonl"
    assert state.read_bytes() == b""
    assert not (machine.home / ".claude" / "projects").exists()
    assert json.loads((machine.home / ".claude.json").read_text())["projects"].keys() == {
        str(machine.work)
    }
    assert machine.digest() == before
    await place.end("s2")

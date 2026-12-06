"""The claude-code plugin on the local place, in the test's own tmux, with a stand-in for
Claude Code (`tests/claude_stand_in.py`) and a home of the test's own."""

import hashlib
import json
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, Literal

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Harness, LaunchRequest, Running
from qoqpit.kernel.places import Place
from qoqpit.testing.harnesses import take, until
from tests.chats import chat, send, texts
from tests.claude_code import claude_code, load
from tests.places import kernel_place, own_tmux
from tests.sessions import create, listed
from tests.test_usage import replies, usage_of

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


def subagent_reply(reply: str, output: int) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "isSidechain": True,
            "timestamp": datetime.now(UTC).isoformat(),
            "message": {
                "id": reply,
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": "A private subagent reply."}],
                "usage": {
                    "cache_creation_input_tokens": 1_000_000,
                    "cache_creation": {
                        "ephemeral_5m_input_tokens": 250_000,
                        "ephemeral_1h_input_tokens": 750_000,
                    },
                    "output_tokens": output,
                },
            },
        }
    )


def test_an_unreadable_subagent_file_does_not_hide_the_other_replies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = tmp_path / "session.jsonl"
    folder = transcript.with_suffix("") / "subagents"
    folder.mkdir(parents=True)
    unreadable = folder / "agent-a.jsonl"
    unreadable.write_text(subagent_reply("recovered", 2) + "\n")
    (folder / "agent-b.jsonl").write_text(subagent_reply("available", 5) + "\n")
    reader = load("usage_source")
    open_file = Path.open

    def deny(path: Path, mode: Literal["rb"]) -> BinaryIO:
        if path == unreadable:
            raise PermissionError(path)
        return open_file(path, mode)

    with monkeypatch.context() as inaccessible:
        inaccessible.setattr(Path, "open", deny)
        positions, rows = reader.read_subagents([str(transcript)], {})
    assert [figures.reply for _, figures in rows] == ["available"]

    positions, rows = reader.read_subagents([str(transcript)], positions)
    assert [figures.reply for _, figures in rows] == ["recovered"]
    _, rows = reader.read_subagents([str(transcript)], positions)
    assert rows == []


async def test_subagent_usage_reaches_the_parent_only_as_counts_and_survives_reopen(
    machine: Machine,
) -> None:
    kernel = Kernel(machine.data)
    kernel.usage.interval = 0.05
    async with kernel.running():
        session = await create(
            kernel, harness="claude-code", place="local", folder=str(machine.work)
        )
        id = session["id"]
        await send(kernel, id, "Hello")
        parent_usage = await usage_of(kernel, id, replies(1))
        (transcript,) = (machine.home / ".claude" / "projects").glob("*/*.jsonl")
        folder = transcript.with_suffix("") / "subagents"
        folder.mkdir(parents=True)
        early = subagent_reply("worker-reply", 2)
        late = subagent_reply("worker-reply", 50)
        active = folder / "agent-a.jsonl"
        active.write_text(f"{{broken}}\n{early}\n{late[:-1]}")
        (folder / "agent-b.jsonl").write_text(f"{early}\n")
        other = transcript.with_name("other-session") / "subagents"
        other.mkdir(parents=True)
        unrelated = other / "agent-c.jsonl"
        unrelated.write_text(subagent_reply("unrelated", 200) + "\n")
        (folder / "linked.jsonl").symlink_to(unrelated)

        await usage_of(kernel, id, lambda usage: usage["tokens"]["output"] == 7)
        with active.open("a") as file:
            file.write(late[-1] + "\n")
        counted = await usage_of(kernel, id, lambda usage: usage["tokens"]["output"] == 55)
        assert counted["tokens"]["cacheWrite"] == 1_000_020
        assert counted["tokens"]["cacheWrite1h"] == 750_000
        assert counted["cost"] == pytest.approx(7.251)
        assert texts((await chat(kernel, id))["events"]) == ["Hello", "Echo: Hello"]
        assert (await listed(kernel))[0]["answered"] == "claude-stand-in"
        assert parent_usage["tokens"]["output"] == 5

    (folder / "agent-c.jsonl").write_text(subagent_reply("while-down", 30) + "\n")
    restarted = Kernel(machine.data)
    restarted.usage.interval = 0.05
    async with restarted.running():
        after = await usage_of(restarted, id, replies(3))
        assert after["tokens"]["output"] == 85
        assert after["tokens"]["cacheWrite1h"] == 1_500_000
        assert after["cost"] == pytest.approx(14.5016)
        assert texts((await chat(restarted, id))["events"]) == ["Hello", "Echo: Hello"]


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

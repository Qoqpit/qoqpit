"""The claude-code plugin on the local place, in the test's own tmux, with a stand-in for
Claude Code (`tests/claude_stand_in.py`) and a home of the test's own."""

import base64
import hashlib
import json
import os
import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Literal
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Harness, LaunchRequest, Running
from qoqpit.kernel.places import PLACES, Place
from qoqpit.testing.harnesses import take, until
from tests.chats import chat, send, texts
from tests.claude_code import claude_code, load
from tests.claude_stand_in import HOLD_PROMPT
from tests.places import kernel_place, own_tmux
from tests.sessions import create, listed
from tests.test_codex_local import call, state
from tests.test_codex_local import chat as wait_for_chat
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


@pytest.fixture
async def place(machine: Machine) -> AsyncIterator[Place]:
    async with kernel_place(machine.data) as local:
        yield local


async def started(harness: Harness, place: Place, request: LaunchRequest) -> Running:
    launch = await harness.launch(request, place)
    await place.start(launch.terminal(request.session))
    return Running(request.session, launch, request.session)


async def test_a_session_runs_answers_and_is_followed_again_leaving_the_settings(
    machine: Machine,
    place: Place,
) -> None:
    before = machine.digest()
    harness = claude_code(start=10)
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


async def held(sessions: Path) -> None:
    """Wait until the stand-in, its start hooks and status line run, holds its input box."""
    for _ in range(1000):
        async for _status in anyio.Path(sessions).glob("*.json"):
            return
        await anyio.sleep(0.01)
    pytest.fail("the stand-in did not start")


async def test_the_first_message_waits_for_the_input_box_drawn_after_the_start(
    machine: Machine,
    place: Place,
) -> None:
    """Claude Code runs its start hooks and its status line before it draws its input box: a
    first message given meanwhile is typed once the box is there, not left queued."""
    hold, sessions = machine.home / HOLD_PROMPT, machine.home / ".claude" / "sessions"
    hold.touch()
    harness = claude_code(start=10)
    running = await started(harness, place, LaunchRequest("s1", str(machine.work)))
    given, sent = list[str](), anyio.Event()

    async with harness.open(running, place) as session:

        async def first() -> None:
            given.append(await session.send("Hello"))
            sent.set()

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(first)
            await held(sessions)
            # The box is still not drawn: before it was waited for, the message was left
            # queued within this second, after the settle time.
            with anyio.move_on_after(1):
                await sent.wait()
            hold.unlink()
        assert given == ["delivered"]
        assert [e.text for e in await take(session.events(), 2)] == ["Hello", "Echo: Hello"]
        await until(session, "idle")
        with anyio.fail_after(10):
            await session.end()
    await place.end("s1")


async def test_rejected_command_releases_its_chat_submission_before_the_next_message(
    machine: Machine,
) -> None:
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = (await create(kernel, harness="claude-code", place="local", folder=str(machine.work)))[
            "id"
        ]
        command = "/fixture-unsupported"
        ordinary = "Explain /fixture-unsupported"
        given = [f"{command} first second", command, command, ordinary]
        submissions = [(await send(kernel, id, text))["event"]["id"] for text in given]
        await wait_for_chat(kernel, id, 5, messages_only=True)
        history = await chat(kernel, id)
        assert history["waiting"] == []
        assert texts(history["events"]) == [*given, f"Echo: {ordinary}"]
        first, *same, last, _ = history["events"]
        rejection = f"Unknown command: {command}"
        assert first["result"] == f"{rejection}\nArgs from unknown skill: first second"
        assert [event["result"] for event in same] == [rejection, rejection]
        for submission, settled in zip(submissions[:3], [first, *same], strict=True):
            result = await call(kernel, "kernel.sessions.removeWaiting", id=id, event=submission)
            assert result["outcome"] == "alreadyTaken"
            assert settled["error"] is True
            assert not settled["uncertain"]
        assert last["result"] is None
        await call(kernel, "kernel.sessions.end", id=id)


async def test_a_local_command_menu_holds_the_next_message_until_it_closes(
    machine: Machine,
) -> None:
    kernel = Kernel(machine.data)
    async with kernel.running():
        session = await create(
            kernel, harness="claude-code", place="local", folder=str(machine.work)
        )
        id = session["id"]
        await send(kernel, id, "Say hello")
        await wait_for_chat(kernel, id, 2, messages_only=True)
        await state(kernel, id, "idle")

        await send(kernel, id, "/help")
        opened = await state(kernel, id, "waiting")
        assert opened["waitingFor"] == "question"
        message = "After the menu"
        await send(kernel, id, message)
        page = await chat(kernel, id)
        assert texts(page["waiting"]) == [message]
        assert texts(page["events"]) == ["Say hello", "Echo: Say hello", "/help"]
        assert page["events"][-1]["result"] == "Claude Code shows it in its terminal."

        await call(
            kernel,
            "kernel.terminals.send",
            place="local",
            name=session["terminal"],
            data=base64.b64encode(b"\x1b").decode(),
        )
        await wait_for_chat(kernel, id, 4, messages_only=True)
        page = await chat(kernel, id)
        assert texts(page["events"])[-2:] == [message, f"Echo: {message}"]
        assert [event["text"] for event in page["events"] if event["result"]] == ["/help"]
        assert [row["text"] for row in page["waiting"] if row["text"] == message] == []
        await call(kernel, "kernel.sessions.end", id=id)


def append_warning(transcript: Path, text: str, **fields: object) -> str:
    id = str(uuid4())
    warning = {
        "type": "system",
        "subtype": "informational",
        "level": "warning",
        "isMeta": False,
        "isSidechain": False,
        "sessionId": transcript.stem,
        "timestamp": datetime.now(UTC).isoformat(),
        "uuid": id,
        "content": text,
    }
    with transcript.open("a") as out:
        print(json.dumps(warning | fields), file=out)
    return id


async def test_replay_reconciles_a_rejected_command_and_preserves_a_held_message(
    machine: Machine,
) -> None:
    hold = machine.home / ".fixture-hold-rejection"
    hold.touch()
    command, next_message = "/fixture-unsupported", "The held /message"
    notice = f"Unknown command: {command}"
    first = Kernel(machine.data)
    async with first.running():
        session = await create(
            first, harness="claude-code", place="local", folder=str(machine.work)
        )
        id = session["id"]
        await send(first, id, f"Quote {notice}")
        await wait_for_chat(first, id, 2, messages_only=True)
        await state(first, id, "idle")
        [transcript] = (machine.home / ".claude" / "projects").rglob("*.jsonl")
        historical = append_warning(transcript, notice)
        sent = await send(first, id, command)
        assert sent["delivery"] == "delivered"
        submission = sent["event"]["id"]
        following = (await send(first, id, next_message))["event"]["id"]
        assert [row["id"] for row in (await chat(first, id))["waiting"]] == [submission, following]

    ignored = [historical]
    ignored.append(append_warning(transcript, notice, type="assistant"))
    ignored.append(append_warning(transcript, notice, sessionId=str(uuid4())))
    ignored.append(append_warning(transcript, notice, isSidechain=True))
    ignored.append(append_warning(transcript, notice, timestamp="2001-01-01T00:00:00+00:00"))
    receipt = append_warning(transcript, notice)

    restarted = Kernel(machine.data)
    async with restarted.running():
        await wait_for_chat(restarted, id, 3, messages_only=True)
        history = await chat(restarted, id)
        assert [row["id"] for row in history["waiting"]] == [following]
        assert history["events"][-1]["id"] == receipt
        assert history["events"][-1]["result"] == notice
        assert not {event["id"] for event in history["events"]}.intersection(ignored)
        hold.unlink()
        await wait_for_chat(restarted, id, 5, messages_only=True)
        history = await chat(restarted, id)
        assert history["waiting"] == []
        assert texts(history["events"])[-3:] == [command, next_message, f"Echo: {next_message}"]
        await call(restarted, "kernel.sessions.end", id=id)


async def test_native_queued_messages_remain_accepted_across_a_kernel_restart(
    machine: Machine,
) -> None:
    (machine.home / ".fixture-native-queue").touch()
    first = Kernel(machine.data)
    async with first.running():
        session = await create(
            first, harness="claude-code", place="local", folder=str(machine.work)
        )
        id, terminal = session["id"], session["terminal"]
        await send(first, id, "Hold the fixture turn")
        await state(first, id, "working")
        await wait_for_chat(first, id, 1, messages_only=True)
        texts_queued = ["Second fixture turn", "Third fixture turn"]
        for text in texts_queued:
            assert (await send(first, id, text))["delivery"] == "queued"
        [transcript] = (machine.home / ".claude" / "projects").rglob("*.jsonl")
        place = first.contributions.of(PLACES)["local"].implementation
        assert await native_admissions(place, transcript) == texts_queued
        pending = (await chat(first, id))["waiting"]
        assert texts(pending) == texts_queued

    path = machine.data / "chats" / f"{id}.json"
    kept = json.loads(path.read_text())
    kept.pop("nativeQueue", None)
    path.write_text(json.dumps(kept))

    restarted = Kernel(machine.data)
    async with restarted.running():
        for event in pending:
            result = await call(
                restarted, "kernel.sessions.removeWaiting", id=id, event=event["id"]
            )
            assert result["outcome"] == "alreadyTaken"
        place = restarted.contributions.of(PLACES)["local"].implementation
        async with place.attach(terminal) as client:
            await client.send(b"\x1b[200~Release the fixture queue\x1b[201~\r")
        actual = await wait_for_chat(restarted, id, 5, messages_only=True)
        assert [text for kind, text in actual if kind == "person"] == [
            "Hold the fixture turn",
            "Third fixture turn",
            "Second fixture turn",
        ]
        assert enqueues(transcript) == texts_queued
        assert (await chat(restarted, id))["waiting"] == []
        await call(restarted, "kernel.sessions.end", id=id)


def enqueues(transcript: Path) -> list[str]:
    rows = (json.loads(line) for line in transcript.read_text().splitlines())
    return [entry["content"] for entry in rows if entry.get("operation") == "enqueue"]


async def native_admissions(place: Place, transcript: Path) -> list[str]:
    admitted = []
    with anyio.fail_after(10):
        async for record in place.follow(str(transcript), from_start=True):
            entry = json.loads(record)
            if entry.get("operation") == "enqueue":
                admitted.append(entry["content"])
                if len(admitted) == 2:
                    return admitted
    raise AssertionError("the transcript ended before the two native admissions")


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
        assert own_reply(await listed(kernel)) == ("claude-stand-in", "high")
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
        assert own_reply(await listed(restarted)) == ("claude-stand-in", "high")


def own_reply(sessions: list[dict[str, Any]]) -> tuple[str, str]:
    """The model and effort of the newest reply in the main conversation."""
    return sessions[0]["answered"], sessions[0]["effort"]


async def test_an_untrusted_folder_waits_for_the_person_and_nothing_answers_it(
    machine: Machine,
    place: Place,
) -> None:
    before = machine.digest()
    new = machine.work.parent / "new"
    new.mkdir()
    harness = claude_code(start=0.5)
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

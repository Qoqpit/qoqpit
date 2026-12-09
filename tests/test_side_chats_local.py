"""A side chat of each built-in harness on the local place, in the test's own tmux, with the
stand-ins for Claude Code, Codex and GitHub Copilot and a home of the test's own: the copy,
what it is told, the session untouched while it works, one summary sent back, a restart of
the kernel and closing."""

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.side_chats import FIRST, SUMMARY
from tests.codex import stand_in as codex_stand_in
from tests.places import own_tmux
from tests.sessions import listed, stored_command
from tests.test_codex_local import call, state

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform != "linux", reason="needs /proc"),
    pytest.mark.usefixtures("copilot_cli", "measure_plugin_launchers"),
]
CLAUDE_STAND_IN = Path(__file__).parent / "claude_stand_in.py"
WORK = {"claude-code": "work on it", "codex": "work on the report", "copilot": "work"}
ASKED = "Say which comes first."
Messages = list[tuple[str, str]]
Home = Callable[[Path, Path, Path, pytest.MonkeyPatch], None]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def claude_home(home: Path, programs: Path, work: Path, _: pytest.MonkeyPatch) -> None:
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").write_text("{}\n")
    trusted = {"projects": {str(work): {"hasTrustDialogAccepted": True}}}
    (home / ".claude.json").write_text(json.dumps(trusted))
    claude = programs / "claude"
    claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{CLAUDE_STAND_IN}" "$@"\n')
    claude.chmod(0o755)


def codex_home(home: Path, programs: Path, _: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (home / ".codex").mkdir()
    (home / ".codex" / "config.toml").write_text('model = "model-sol"\n')
    (home / ".codex" / "auth.json").write_text('{"auth_mode": "stand-in"}\n')
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    codex_stand_in(programs)


def copilot_home(home: Path, _: Path, __: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COPILOT_HOME", str(home / ".copilot"))


HOMES: dict[str, Home] = {"claude-code": claude_home, "codex": codex_home, "copilot": copilot_home}


def quick(kernel: Kernel) -> None:
    harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
    harness.timing = type(harness.timing)(check=0.1, quiet=0.5, find=1)


async def messages(kernel: Kernel, id: str, done: Callable[[Messages], bool]) -> Messages:
    """The session's messages, as sender and text, once `done` says they are complete."""
    with anyio.fail_after(30):
        while True:
            events = (await call(kernel, "kernel.sessions.chat", id=id))["events"]
            shown = [(e["sender"]["kind"], e["text"]) for e in events if e["kind"] == "message"]
            if done(shown):
                return shown
            await anyio.sleep(0.1)


async def side_chats(kernel: Kernel) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = (await call(kernel, "kernel.sideChats.list"))["sideChats"]
    return found


async def sent_back(kernel: Kernel) -> dict[str, Any]:
    with anyio.fail_after(30):
        while (await side_chats(kernel))[0]["sendBack"]["state"] == "writing":  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.2)
    return (await side_chats(kernel))[0]


async def idle(kernel: Kernel, id: str) -> None:
    info: dict[str, Any] = {}
    with anyio.move_on_after(20):
        while (info := await call(kernel, "kernel.sessions.get", id=id))["state"] != "idle":  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.1)
    assert info["state"] == "idle", (info["name"], info["state"], info.get("waitingFor"))


def told(harness: str, command: list[str], conversation: str) -> str:
    """What the side chat's launch tells it, once it is checked to copy `conversation`."""
    if harness == "claude-code":
        assert command[command.index("--resume") + 1] == conversation
        assert {"--fork-session", "--session-id", "--system-prompt-snapshot"} <= set(command)
        return command[command.index("--append-system-prompt") + 1]
    if harness == "copilot":
        assert f"--qoqpit-copy-of={conversation}" in command
        folder = Path(command[command.index("--add-dir") + 1])
        agent = command[command.index("--agent") + 1]
        return (folder / ".github" / "agents" / f"{agent}.agent.md").read_text()
    assert (command[1], command[-1]) == ("fork", conversation)
    return ""


def answered(shown: Messages) -> bool:
    return any(s == "session" for s, _ in shown) and shown[-1][0] == "agent"


def stand_ins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str) -> tuple[Path, Path]:
    """The test's own HOME and the harness's stand-in first on PATH; its work and data folders."""
    home, work, programs, data = (tmp_path / name for name in ("home", "work", "bin", "data"))
    for folder in (home, work, programs):
        folder.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    HOMES[harness](home, programs, work, monkeypatch)
    return work, data


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_a_side_chat_on_the_stand_ins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str
) -> None:
    work, data = stand_ins(tmp_path, monkeypatch, harness)
    with own_tmux(data):
        kernel = Kernel(data)
        async with kernel.running():
            quick(kernel)
            new = {"harness": harness, "place": "local", "folder": str(work), "name": "Release"}
            main = await call(kernel, "kernel.sessions.create", **new)
            await call(kernel, "kernel.sessions.send", id=main["id"], text="Hello")
            main = await state(kernel, main["id"], "idle")
            await call(kernel, "kernel.sessions.send", id=main["id"], text=WORK[harness])
            await state(kernel, main["id"], "working")

            side = (await call(kernel, "kernel.sideChats.open", id=main["id"]))["chat"]
            await call(kernel, "kernel.sessions.send", id=side["id"], text=ASKED)
            asked = await messages(
                kernel, side["id"], lambda m: m[-1:] == [("agent", f"Echo: {ASKED}")]
            )
            still = await call(kernel, "kernel.sessions.get", id=main["id"])
            note = told(harness, stored_command(data, side["id"]), still["conversation"])
            sessions = await listed(kernel)
            await call(kernel, "kernel.sessions.stop", id=main["id"])
            await idle(kernel, main["id"])
            await idle(kernel, side["id"])
            await call(kernel, "kernel.sideChats.sendBack", id=side["id"])
            sent = await sent_back(kernel)
            summed = await messages(kernel, main["id"], answered)
            # Why: the summary's turn ends after it was sent back; stopped before, the
            # restarted kernel would find the side chat's agent still at it.
            await idle(kernel, side["id"])
        again = Kernel(data)
        async with again.running():
            quick(again)
            # Why: the side chat's agent is followed again after the restart, and its state
            # comes from its transcript once read.
            await idle(again, side["id"])
            [kept] = await side_chats(again)
            after = [session["id"] for session in await listed(again)]
            closed = (await call(again, "kernel.sideChats.close", id=side["id"]))["chat"]
            await call(again, "kernel.sessions.end", id=main["id"])

    assert side["conversation"] != still["conversation"]
    assert asked[:2] == [("person", "Hello"), ("agent", "Echo: Hello")]
    if note:
        assert 'the session "Release"' in note
    else:
        [(_, given)] = [each for each in asked if each[0] == "kernel"]
        assert 'the session "Release"' in given
        assert given.endswith(FIRST)
    assert still["state"] == "working"
    assert main["conversation"] in (None, still["conversation"])
    assert [session["id"] for session in sessions] == [main["id"]]
    assert sent["sendBack"]["state"] == "sent"
    assert [text for sender, text in summed if sender == "session"] == [f"Echo: {SUMMARY}"]
    assert (kept["chat"]["id"], kept["chat"]["state"]) == (side["id"], "idle")
    assert after == [main["id"]]
    assert closed["state"] == "ended"

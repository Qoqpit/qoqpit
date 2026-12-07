"""A session whose agent stopped while the kernel was away is resumed by itself when the
kernel starts again, with each built-in harness's stand-in in a real local tmux."""

import json
import os
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from tests.chats import send
from tests.codex import stand_in
from tests.places import kernel_place, own_tmux
from tests.sessions import create
from tests.test_claude_code_local import STAND_IN
from tests.test_codex_local import SAVED, call, chat, state

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli", "measure_plugin_launchers")]

STARTED_AGAIN = "The agent was started again in this conversation."


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def prepared(harness: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The working folder, with the harness's stand-in signed in for it."""
    home, work, programs = tmp_path / "home", tmp_path / "work", tmp_path / "bin"
    for folder in (home, work, programs):
        folder.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    if harness == "claude-code":
        (home / ".claude").mkdir()
        (home / ".claude" / "settings.json").write_text("{}\n")
        trusted = {"projects": {str(work): {"hasTrustDialogAccepted": True}}}
        (home / ".claude.json").write_text(json.dumps(trusted))
        claude = programs / "claude"
        claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{STAND_IN}" "$@"\n')
        claude.chmod(0o755)
    elif harness == "codex":
        (home / ".codex").mkdir()
        (home / ".codex" / "config.toml").write_text(SAVED)
        (home / ".codex" / "auth.json").write_text('{"auth_mode": "stand-in"}\n')
        monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
        stand_in(programs)
    else:
        monkeypatch.setenv("COPILOT_HOME", str(home / ".copilot"))
    return work


def quick(kernel: Kernel) -> None:
    codex: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
    codex.timing = type(codex.timing)(check=0.1, quiet=0.5, find=1)


async def told_again(kernel: Kernel, id: str) -> list[str]:
    """The kernel's notices in the chat, once it said that the agent was started again."""
    with anyio.fail_after(10):
        while True:
            notices = [text for kind, text in await chat(kernel, id, 0) if kind == "kernel"]
            if STARTED_AGAIN in notices:
                return notices
            await anyio.sleep(0.1)


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_an_agent_that_stopped_with_the_kernel_is_started_again_in_its_conversation(
    harness: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, data = prepared(harness, tmp_path, monkeypatch), tmp_path / "data"
    with own_tmux(data):
        kernel = Kernel(data)
        async with kernel.running():
            quick(kernel)
            session = await create(kernel, harness=harness, place="local", folder=str(work))
            id = session["id"]
            await send(kernel, id, "Hello")
            await chat(kernel, id, 2, messages_only=True)
            answered = await state(kernel, id, "idle")
        async with kernel_place(data) as place:
            await place.end(session["terminal"])

        kernel = Kernel(data)
        async with kernel.running():
            quick(kernel)
            resumed = await state(kernel, id, "idle")
            notices = await told_again(kernel, id)
            await send(kernel, id, "Again")
            told = await chat(kernel, id, 4, messages_only=True)
            await call(kernel, "kernel.sessions.end", id=id)
            await state(kernel, id, "ended")

    assert resumed["conversation"] == answered["conversation"] is not None
    assert notices == [STARTED_AGAIN]
    assert told == [
        ("person", "Hello"),
        ("agent", "Echo: Hello"),
        ("person", "Again"),
        ("agent", "Echo: Again"),
    ]

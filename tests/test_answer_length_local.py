"""The answer length with each built-in harness on the local place, in the test's own tmux,
with the stand-ins for Claude Code, Codex and Copilot and a home of the test's own: a typed
message asking for Short gives the agent its note once, after the words, and the
conversation shows the words alone with the length, also after the kernel starts again."""

import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.answer_lengths import NOTE
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from tests.codex import stand_in as codex_stand_in
from tests.copilot_stand_in import stand_in as copilot_stand_in
from tests.places import own_tmux

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform != "linux", reason="needs /proc"),
    pytest.mark.usefixtures("measure_plugin_launchers"),
]
CLAUDE = Path(__file__).with_name("claude_stand_in.py")
ASKED = "Why does the build fail?"
SHORT = NOTE.format(label="Short", limit=800)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Path]]:
    """The kernel's data and the folder the agents work in, with the three stand-ins first
    on the path and their settings in the test's home."""
    home, work, programs = tmp_path / "home", tmp_path / "work", tmp_path / "bin"
    for folder in (home / ".claude", home / ".codex", home / ".copilot", work, programs):
        folder.mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text("{}\n")
    trusted = {"projects": {str(work): {"hasTrustDialogAccepted": True}}}
    (home / ".claude.json").write_text(json.dumps(trusted))
    (home / ".codex" / "config.toml").write_text('model = "model-sol"\n')
    (home / ".codex" / "auth.json").write_text('{"auth_mode": "stand-in"}\n')
    claude = programs / "claude"
    claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{CLAUDE}" "$@"\n')
    claude.chmod(0o755)
    codex_stand_in(programs)
    copilot_stand_in(programs)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("COPILOT_HOME", str(home / ".copilot"))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    with own_tmux(tmp_path / "data"):
        yield tmp_path / "data", work


async def messages(kernel: Kernel, id: str, count: int) -> list[dict[str, Any]]:
    page: dict[str, Any] = {}
    with anyio.move_on_after(20):
        while True:
            page = await kernel.call("kernel.sessions.chat", {"id": id})
            shown = [event for event in page["events"] if event["kind"] == "message"]
            if len(shown) >= count:
                return shown
            await anyio.sleep(0.1)
    session = await kernel.call("kernel.sessions.get", {"id": id})
    raise AssertionError((session["state"], session.get("reason"), page))


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_the_note_reaches_the_agent_once_and_the_chat_keeps_the_words_after_a_restart(
    machine: tuple[Path, Path], harness: str
) -> None:
    data, work = machine
    kernel = Kernel(data)
    async with kernel.running():
        if harness == "codex":
            codex: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
            codex.timing = type(codex.timing)(check=0.1, quiet=0.5, find=1)
        params = {"harness": harness, "place": "local", "folder": str(work)}
        session = await kernel.call("kernel.sessions.create", params)
        id = session["id"]
        if harness == "copilot":
            # Copilot's box shows only its last rows once it fills half the terminal, so that
            # a paste longer than that cannot be confirmed; the terminal view gives it room.
            room = {"place": "local", "name": session["terminal"], "width": 120, "height": 40}
            await kernel.call("kernel.terminals.resize", room)
        sent = {"id": id, "text": ASKED, "answerLength": "short"}
        await kernel.call("kernel.sessions.send", sent)
        live = await messages(kernel, id, 2)

    kernel = Kernel(data)
    async with kernel.running():
        again = await messages(kernel, id, 2)
        await kernel.call("kernel.sessions.end", {"id": id})

    asked, answer = live[:2]
    assert (asked["sender"]["kind"], asked["text"], asked["answerLength"]) == (
        "person",
        ASKED,
        "short",
    )
    assert answer["sender"]["kind"] == "agent"
    assert answer["text"].startswith(f"Echo: {ASKED}")
    assert answer["text"].count("[Answer length: Short (800 characters).") == 1
    assert " ".join(SHORT.split()) in " ".join(answer["text"].split())
    assert [(e["text"], e.get("answerLength")) for e in again[:1]] == [(ASKED, "short")]

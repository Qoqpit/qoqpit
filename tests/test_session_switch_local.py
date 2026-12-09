"""A session's agent is switched between each pair of built-in harnesses, with their
stand-ins in a real local tmux: the session goes on with the new agent in a new
conversation that is pointed at the earlier one, written to a file."""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import LaunchRequest
from qoqpit.kernel.session_kinds import SessionKinds
from tests.chats import send
from tests.codex import stand_in
from tests.places import own_tmux
from tests.sessions import create
from tests.test_claude_code_local import STAND_IN
from tests.test_codex_local import SAVED, call, chat, state
from tests.test_session_resume_local import quick

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli", "measure_plugin_launchers")]

BUILT_IN = ("claude-code", "codex", "copilot")
PAIRS = [(first, second) for first in BUILT_IN for second in BUILT_IN if first != second]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The working folder, with each harness's stand-in installed and signed in for it."""
    home, work, programs = tmp_path / "home", tmp_path / "work", tmp_path / "bin"
    for folder in (home, work, programs, home / ".claude", home / ".codex", home / ".copilot"):
        folder.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    (home / ".claude" / "settings.json").write_text("{}\n")
    (home / ".claude" / ".credentials.json").write_text("{}\n")
    trusted = {"projects": {str(work): {"hasTrustDialogAccepted": True}}}
    (home / ".claude.json").write_text(json.dumps(trusted))
    claude = programs / "claude"
    claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{STAND_IN}" "$@"\n')
    claude.chmod(0o755)
    (home / ".codex" / "config.toml").write_text(SAVED)
    (home / ".codex" / "auth.json").write_text('{"auth_mode": "stand-in"}\n')
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    stand_in(programs)
    (home / ".copilot" / "config.json").write_text("{}\n")
    monkeypatch.setenv("COPILOT_HOME", str(home / ".copilot"))
    return work


def requests_of(monkeypatch: pytest.MonkeyPatch) -> list[LaunchRequest]:
    """Every launch request the kernel makes, in order."""
    made: list[LaunchRequest] = []
    request = SessionKinds.request

    async def kept(self: SessionKinds, *args: Any) -> tuple[LaunchRequest, dict[str, str], Any]:
        answer = await request(self, *args)
        made.append(answer[0])
        return answer

    monkeypatch.setattr(SessionKinds, "request", kept)
    return made


async def found_conversation(kernel: Kernel, id: str) -> dict[str, Any]:
    """The session, once its agent's conversation is known; Codex knows its own only once
    it wrote its first turn."""
    with anyio.fail_after(10):
        while True:
            info: dict[str, Any] = await call(kernel, "kernel.sessions.get", id=id)
            if info["conversation"] is not None:
                return info
            await anyio.sleep(0.1)


@pytest.mark.parametrize(("first", "second"), PAIRS)
async def test_a_session_switches_its_agent_between_the_built_in_harnesses(
    first: str, second: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, data = ready(tmp_path, monkeypatch), tmp_path / "data"
    requests = requests_of(monkeypatch)
    with own_tmux(data):
        kernel = Kernel(data)
        async with kernel.running():
            quick(kernel)
            params = {"harness": first, "place": "local", "folder": str(work)}
            session = await create(kernel, **params, name="Release notes")
            id = session["id"]
            await send(kernel, id, "Hello")
            await chat(kernel, id, 2, messages_only=True)
            before = await state(kernel, id, "idle")
            offered = await call(kernel, "kernel.sessions.switchChoices", id=id)
            switched = await call(kernel, "kernel.sessions.switch", id=id, harness=second)
            after = await state(kernel, id, "idle")
            await send(kernel, id, "Again")
            told = await chat(kernel, id, 4, messages_only=True)
            answered = await found_conversation(kernel, id)
            notices = [text for kind, text in await chat(kernel, id, 0) if kind == "kernel"]
            instructions = requests[-1].instructions or ""
            found = re.search(r"conversation so far in (.+?), in sections", instructions)
            conversation = await anyio.Path(found[1]).read_text() if found else ""
            await call(kernel, "kernel.sessions.end", id=id)
            await state(kernel, id, "ended")

    names = {choice["harness"]: choice["name"] for choice in offered["choices"]}
    assert next(choice["harness"] for choice in offered["choices"]) == first
    assert [choice["reason"] for choice in offered["choices"]] == [None, None, None]
    kept = ("name", "kind", "folder", "place", "created")
    assert {key: switched.get(key) for key in kept} == {key: before.get(key) for key in kept}
    assert (switched["harness"], after["harness"]) == (second, second)
    assert answered["conversation"] not in {None, before["conversation"]}
    assert "switch" not in after
    assert told == [
        ("person", "Hello"),
        ("agent", "Echo: Hello"),
        ("person", "Again"),
        ("agent", "Echo: Again"),
    ]
    assert notices == [f"{names[second]} took over from {names[first]}"]
    assert requests[-1].resume is None
    assert found is not None
    assert before["conversation"] in instructions
    assert "Echo: Hello" not in instructions
    assert "Hello" in conversation
    assert "Echo: Hello" in conversation

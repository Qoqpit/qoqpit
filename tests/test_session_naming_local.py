"""Claude Code's stand-in, in a real local tmux, names a numbered session from its first
exchange, asked in print mode with nothing kept."""

import json
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from tests.chats import send
from tests.claude_stand_in import NAME_ANSWER
from tests.places import own_tmux
from tests.sessions import create
from tests.test_codex_local import call, chat, state
from tests.test_session_resume_local import prepared

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def renamed(kernel: Kernel, id: str) -> dict[str, Any]:
    session: dict[str, Any] = await call(kernel, "kernel.sessions.get", id=id)
    with anyio.fail_after(20):
        while session["name"] != NAME_ANSWER:
            await anyio.sleep(0.1)
            session = await call(kernel, "kernel.sessions.get", id=id)
    return session


async def test_claude_code_names_a_session_from_its_first_exchange(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    work, data = prepared("claude-code", tmp_path, monkeypatch), tmp_path / "data"
    with own_tmux(data):
        kernel = Kernel(data)
        async with kernel.running():
            session = await create(kernel, harness="claude-code", place="local", folder=str(work))
            await send(kernel, session["id"], "Fix the login form, please.")
            await chat(kernel, session["id"], 2, messages_only=True)
            await state(kernel, session["id"], "idle")
            named = await renamed(kernel, session["id"])
            await call(kernel, "kernel.sessions.end", id=session["id"])

    asked = json.loads((tmp_path / "home" / ".claude-question-asked").read_text())
    arguments = asked["arguments"]
    assert (session["name"], named["namedBy"]) == ("Claude Code 1", "conversation")
    assert arguments[:4] == ["-p", "--model", "haiku", "--tools"]
    assert arguments[4] == ""
    assert {"--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"} <= set(
        arguments
    )
    settings = json.loads(arguments[arguments.index("--settings") + 1])
    assert (settings["disableAllHooks"], settings["autoMemoryEnabled"]) == (True, False)
    assert arguments[arguments.index("--max-budget-usd") + 1] == "0.05"
    assert "three words" in arguments[arguments.index("--system-prompt") + 1]
    assert "FIRST MESSAGE\nFix the login form, please." in asked["question"]
    assert asked["folder"].endswith(f"name-{session['id']}")
    assert not await anyio.Path(asked["folder"]).exists()
    assert (
        f"session {session['id']} was asked for a name: claude-haiku-stand-in, 120 fresh "
        "input, 0 cache write, 30 cache read and 4 output tokens, $0.000137"
    ) in caplog.messages

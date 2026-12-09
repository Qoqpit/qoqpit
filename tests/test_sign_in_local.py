"""Each harness's stand-in not signed in, on the local place in the test's own tmux, through the
public API: the session waits for a login with where to sign in in its harness's words, the
messages sent meanwhile are kept, and they go, in order, once it is signed in."""

import base64
import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from tests.chats import chat, send, texts
from tests.codex import stand_in
from tests.copilot_stand_in import SIGNED_OUT as COPILOT_SIGNED_OUT
from tests.places import own_tmux
from tests.sessions import create
from tests.test_codex_local import FIND_TIMEOUT, SAVED, call, state
from tests.test_codex_local import chat as wait_for_chat

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform != "linux", reason="needs /proc"),
    pytest.mark.usefixtures("measure_plugin_launchers"),
]
CLAUDE = Path(__file__).parent / "claude_stand_in.py"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@contextmanager
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The test's own home and programs first in PATH, and its own tmux; the data folder."""
    home, programs = tmp_path / "home", tmp_path / "bin"
    for folder in (home, programs, tmp_path / "work"):
        folder.mkdir(parents=True, exist_ok=True)
    stand_in(programs)
    claude = programs / "claude"
    claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{CLAUDE}" "$@"\n')
    claude.chmod(0o755)
    with monkeypatch.context() as patched:
        patched.setenv("HOME", str(home))
        patched.setenv("CODEX_HOME", str(home / ".codex"))
        patched.setenv("COPILOT_HOME", str(home / ".copilot"))
        patched.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
        with own_tmux(tmp_path / "data"):
            yield tmp_path / "data"


async def signed_out(kernel: Kernel, id: str, words: str) -> dict[str, Any]:
    info = await state(kernel, id, "waiting")
    assert info["waitingFor"] == "login"
    assert info["reason"].startswith("Sign in on ")
    assert f"{words}. Messages sent meanwhile wait until then." in info["reason"]
    return info


async def kept(kernel: Kernel, id: str, wanted: list[str]) -> None:
    with anyio.fail_after(10):
        while texts((await chat(kernel, id))["waiting"]) != wanted:  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.1)


async def type_in(kernel: Kernel, session: dict[str, Any], text: str) -> None:
    data = base64.b64encode(b"\x1b[200~" + text.encode() + b"\x1b[201~\r").decode()
    terminal = {"place": "local", "name": session["terminal"]}
    await call(kernel, "kernel.terminals.send", **terminal, data=data)


async def test_codex_not_signed_in_keeps_the_message_until_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with machine(tmp_path, monkeypatch) as data:
        (tmp_path / "home" / ".codex").mkdir()
        (tmp_path / "home" / ".codex" / "config.toml").write_text(SAVED)
        kernel = Kernel(data)
        async with kernel.running():
            harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
            harness.timing = type(harness.timing)(check=0.1, find=FIND_TIMEOUT)
            folder = str(tmp_path / "work")
            id = (await create(kernel, harness="codex", place="local", folder=folder))["id"]
            await signed_out(kernel, id, "choose Sign in with ChatGPT in Codex's terminal")
            assert (await send(kernel, id, "Hello"))["delivery"] == "queued"
            await kept(kernel, id, ["Hello"])

            (tmp_path / "home" / ".codex" / "auth.json").write_text('{"auth_mode": "stand-in"}\n')
            told = await wait_for_chat(kernel, id, 2, messages_only=True)
            assert told == [("person", "Hello"), ("agent", "Echo: Hello")]
            assert (await chat(kernel, id))["waiting"] == []
            await call(kernel, "kernel.sessions.end", id=id)


async def test_claude_code_not_signed_in_keeps_what_follows_its_error_until_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude Code records the message it refuses and answers it with its error; the messages
    sent after it wait in Qoqpit."""
    with machine(tmp_path, monkeypatch) as data:
        settings = tmp_path / "home" / ".claude"
        settings.mkdir()
        (settings / "settings.json").write_text("{}\n")
        trusted = {"projects": {str(tmp_path / "work"): {"hasTrustDialogAccepted": True}}}
        (tmp_path / "home" / ".claude.json").write_text(json.dumps(trusted))
        (settings / "fixture-signed-out").write_text("")
        kernel = Kernel(data)
        async with kernel.running():
            folder = str(tmp_path / "work")
            session = await create(kernel, harness="claude-code", place="local", folder=folder)
            id = session["id"]
            await send(kernel, id, "Hello")
            told = await wait_for_chat(kernel, id, 2, messages_only=True)
            assert told == [("person", "Hello"), ("agent", "Not logged in · Please run /login")]
            await signed_out(kernel, id, "run /login in Claude Code's terminal")
            assert (await send(kernel, id, "Second"))["delivery"] == "queued"
            await kept(kernel, id, ["Second"])
            await anyio.sleep(0.5)
            assert texts((await chat(kernel, id))["waiting"]) == ["Second"]

            await type_in(kernel, session, "/login")
            told = await wait_for_chat(kernel, id, 4, messages_only=True)
            assert told[-2:] == [("person", "Second"), ("agent", "Echo: Second")]
            assert (await chat(kernel, id))["waiting"] == []
            await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.usefixtures("copilot_cli")
async def test_copilot_not_signed_in_keeps_the_messages_it_did_not_send_until_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Copilot sends none of a message it refuses: that one waits again, before the next."""
    with machine(tmp_path, monkeypatch) as data:
        copilot_home = tmp_path / "home" / ".copilot"
        copilot_home.mkdir()
        (copilot_home / COPILOT_SIGNED_OUT).write_text("")
        kernel = Kernel(data)
        async with kernel.running():
            folder = str(tmp_path / "work")
            session = await create(kernel, harness="copilot", place="local", folder=folder)
            id = session["id"]
            await state(kernel, id, "idle")
            await send(kernel, id, "Hello")
            await signed_out(kernel, id, "run /login in GitHub Copilot's terminal")
            await kept(kernel, id, ["Hello"])
            assert (await send(kernel, id, "Second"))["delivery"] == "queued"
            await kept(kernel, id, ["Hello", "Second"])
            assert (await chat(kernel, id))["events"] == []

            await type_in(kernel, session, "/login")
            told = await wait_for_chat(kernel, id, 4, messages_only=True)
            assert told == [
                ("person", "Hello"),
                ("agent", "Echo: Hello"),
                ("person", "Second"),
                ("agent", "Echo: Second"),
            ]
            assert (await chat(kernel, id))["waiting"] == []
            await call(kernel, "kernel.sessions.end", id=id)

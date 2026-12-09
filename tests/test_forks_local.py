"""A fork of each built-in harness's session on the local place, in the test's own tmux, with
the stand-ins for Claude Code, Codex and GitHub Copilot and a home of the test's own: the
copy in its own conversation, told what it is, knowing the earlier conversation, in the
original's folder for Claude Code and in a new worktree for the others, right after the
original, which goes on working, and kept across a restart of the kernel; and a fork that
fails after its copy was made, whose copy its harness removes from its own files."""

import os
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.side_chats import FIRST
from tests.places import own_tmux
from tests.sessions import listed, refusal, stored_command
from tests.test_codex_local import call, state
from tests.test_session_worktrees import git, sample_repo
from tests.test_side_chats_local import ASKED, HOMES, WORK, idle, messages, quick, told

STORES = {
    "claude-code": (".claude/projects", "*/*.jsonl"),
    "codex": (".codex/sessions", "*/*/*/*.jsonl"),
    "copilot": (".copilot/session-state", "*"),
}
"""Where each harness keeps its conversations in the home, and what one of them is there."""

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform != "linux", reason="needs /proc"),
    pytest.mark.usefixtures("copilot_cli", "measure_plugin_launchers"),
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def working(kernel: Kernel, harness: str, work: Path) -> dict[str, Any]:
    """The session Release, after one exchange, at work on a long task."""
    new: dict[str, Any] = {"harness": harness, "place": "local", "folder": str(work)}
    new |= {"name": "Release"} | trusted(harness)
    main = await call(kernel, "kernel.sessions.create", **new)
    await call(kernel, "kernel.sessions.send", id=main["id"], text="Hello")
    main = await state(kernel, main["id"], "idle")
    await call(kernel, "kernel.sessions.send", id=main["id"], text=WORK[harness])
    await state(kernel, main["id"], "working")
    return main


def trusted(harness: str) -> dict[str, Any]:
    """The workspace trust a start of the harness consents to, as the page gives it."""
    return {} if harness == "copilot" else {"trustWorkspace": True}


def where(harness: str, copy: Path) -> dict[str, Any]:
    """Claude Code's fork in the original's folder, the others' in a new worktree."""
    if harness == "claude-code":
        return {}
    worktree = {"workspace": "worktree", "folder": str(copy), "branch": "release-copy"}
    return worktree | trusted(harness)


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_a_fork_on_the_stand_ins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str
) -> None:
    home, programs, data = (tmp_path / name for name in ("home", "bin", "data"))
    for folder in (home, programs):
        folder.mkdir()
    work = await sample_repo(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    HOMES[harness](home, programs, work, monkeypatch)
    copy = tmp_path / "sample-release"
    with own_tmux(data):
        kernel = Kernel(data)
        async with kernel.running():
            quick(kernel)
            main = await working(kernel, harness, work)
            options = await call(kernel, "kernel.sessions.forkOptions", id=main["id"])
            fork = await call(kernel, "kernel.sessions.fork", id=main["id"], **where(harness, copy))
            await call(kernel, "kernel.sessions.send", id=fork["id"], text=ASKED)
            asked = await messages(
                kernel, fork["id"], lambda m: m[-1:] == [("agent", f"Echo: {ASKED}")]
            )
            still = await call(kernel, "kernel.sessions.get", id=main["id"])
            note = told(harness, stored_command(data, fork["id"]), still["conversation"])
            order = await call(kernel, "kernel.sessionGroups.list")
            on = None if harness == "claude-code" else await git(copy, "branch", "--show-current")
            await call(kernel, "kernel.sessions.stop", id=main["id"])
            await idle(kernel, main["id"])
        again = Kernel(data)
        async with again.running():
            quick(again)
            after = [(s["id"], s.get("fork", {}).get("session")) for s in await listed(again)]
            await call(again, "kernel.sessions.end", id=fork["id"])
            await call(again, "kernel.sessions.end", id=main["id"])

    assert fork["name"] == "Release (copy)"
    assert fork["conversation"] != still["conversation"]
    assert asked[:2] == [("person", "Hello"), ("agent", "Echo: Hello")]
    if note:
        assert 'This session is a fork: a copy of the conversation of the session "Release"' in note
    else:
        [(_, given)] = [each for each in asked if each[0] == "kernel"]
        assert 'the session "Release"' in given
        assert given.endswith(FIRST)
    assert still["state"] == "working"
    assert [unit["session"] for unit in order["units"]] == [main["id"], fork["id"]]
    assert after == [(main["id"], None), (fork["id"], main["id"])]
    assert (options["worktree"], fork["folder"], on) == (
        (False, str(work), None) if harness == "claude-code" else (True, str(copy), "release-copy")
    )


def stored(home: Path, harness: str) -> set[str]:
    """The conversations the harness keeps in the home."""
    folder, pattern = STORES[harness]
    return {path.name for path in (home / folder).glob(pattern)}


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_a_fork_that_fails_after_its_copy_leaves_no_copy_in_the_harness_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str
) -> None:
    home, programs, data = (tmp_path / name for name in ("home", "bin", "data"))
    for folder in (home, programs):
        folder.mkdir()
    work = await sample_repo(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    HOMES[harness](home, programs, work, monkeypatch)
    copies: list[set[str]] = []

    async def no_notes(_: str, __: str) -> None:
        with anyio.move_on_after(10):
            while stored(home, harness) == before:  # noqa: ASYNC110 - the files are polled
                await anyio.sleep(0.1)
        copies.append(stored(home, harness) - before)
        raise RuntimeError("the notes could not be read")

    with own_tmux(data):
        kernel = Kernel(data)
        async with kernel.running():
            quick(kernel)
            main = await working(kernel, harness, work)
            before = stored(home, harness)
            kernel.sessions.copies.share_notes = no_notes
            params = {"id": main["id"], **where(harness, tmp_path / "sample-release")}
            refused = await refusal(kernel, "kernel.sessions.fork", params)
            after = stored(home, harness)
            sessions = [s["id"] for s in await listed(kernel)]
            await call(kernel, "kernel.sessions.end", id=main["id"])

    assert refused.data["step"] == "notes"
    assert "left" not in refused.data
    [copy] = copies
    assert len(copy) == 1
    assert after == before
    assert sessions == [main["id"]]

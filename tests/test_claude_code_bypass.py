"""A Claude Code session starts in bypass permissions unless another mode is picked, and the
plugin accepts the stand-in's question about them at the start, so it starts without the
person."""

import json

import pytest

from qoqpit.kernel.core import Kernel
from tests.claude_code import load
from tests.test_claude_code_local import Machine, machine
from tests.test_claude_code_local import pytestmark as claude_marks
from tests.test_codex_local import call, state
from tests.test_codex_local import chat as wait_for_chat

pytestmark = claude_marks
claude_machine = machine
BYPASS = load("bypass")
DOWN, ENTER = b"\x1b[B", b"\r"


@pytest.mark.parametrize("lost", [False, True], ids=["keys-taken", "first-key-lost"])
async def test_a_new_session_starts_in_bypass_permissions_and_accepts_them_by_itself(
    claude_machine: Machine, *, lost: bool
) -> None:
    machine = claude_machine
    if lost:
        (machine.home / ".fixture-bypass-lose-key").touch()
    kernel = Kernel(machine.data)
    async with kernel.running():
        defaults = await call(kernel, "kernel.sessionDefaults.list")
        claude = next(d for d in defaults["harnesses"] if d["harness"] == "claude-code")
        assert claude["permissionMode"] == "bypassPermissions"
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(machine.work),
            message="First prompt",
        )
        id = session["id"]
        assert session["permissionMode"] == "bypassPermissions"
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        await state(kernel, id, "idle")
        keys = (machine.home / ".fixture-bypass-input").read_bytes()
        assert keys == (DOWN if lost else b"") + DOWN + ENTER
        known = json.loads((machine.home / ".claude.json").read_text())
        assert known["bypassPermissionsModeAccepted"] is True
        await call(kernel, "kernel.sessions.end", id=id)


async def test_a_session_started_in_another_mode_is_not_asked_about_bypass(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    kernel = Kernel(machine.data)
    async with kernel.running():
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(machine.work),
            permissionMode="manual",
            message="First prompt",
        )
        id = session["id"]
        assert session["permissionMode"] == "manual"
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        assert not (machine.home / ".fixture-bypass-input").exists()
        await call(kernel, "kernel.sessions.end", id=id)


QUESTION = [
    "WARNING: Claude Code running in Bypass",
    "Permissions mode",
    "By proceeding, you accept all responsibility.",
    "\u276f 1. No, exit",
    "2. Yes, I accept",
    "Enter to confirm · Esc to exit",
]


def test_only_the_whole_bypass_question_with_one_marked_choice_is_answered() -> None:
    selection = BYPASS.selection
    assert selection(QUESTION) is False
    accepting = [*QUESTION[:3], "1. No, exit", "\u276f 2. Yes, I accept", QUESTION[-1]]
    assert selection(accepting) is True
    for other in (
        QUESTION[2:],
        [line for line in QUESTION if "Yes" not in line],
        [*QUESTION[:3], "\u276f 1. No, exit", "\u276f 2. Yes, I accept"],
        [*QUESTION[:3], "1. No, exit", "2. Yes, I accept"],
        ["Accessing workspace:", "\u276f No, exit", "Yes, I trust this folder"],
    ):
        assert selection(other) is None
    assert BYPASS.started_in_bypass(["claude", "--permission-mode", "bypassPermissions"])
    assert not BYPASS.started_in_bypass(["claude", "--permission-mode", "manual"])

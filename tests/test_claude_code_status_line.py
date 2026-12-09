"""Claude Code's own share of its context on auto, in the stand-in, through the status line
command the plugin gives each launch in its own settings: shown from the first reply, with what
it is a share of by Claude Code's version, gone before it, after a compaction and with
compaction turned off; the person's own status line still printed, and one that fails or is
missing harms nothing."""

import json
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from tests.sessions import stored_command
from tests.test_claude_code_changes import change
from tests.test_claude_code_context import context
from tests.test_claude_code_local import Machine, machine
from tests.test_claude_code_local import pytestmark as claude_marks
from tests.test_codex_local import call, chat, state

pytestmark = claude_marks
claude_machine = machine
PRINTED = "status-line.txt"


def on_auto(machine: Machine, *, version: str | None = None, line: str | None = None) -> None:
    """Claude Code on auto compacting at 400 tokens, so that the stand-in's 60 are 15%."""
    (machine.home / ".fixture-auto-window").write_text("400")
    if version is not None:
        (machine.home / ".fixture-claude-version").write_text(version)
    if line is not None:
        kept = json.loads(machine.settings.read_text())
        kept["statusLine"] = {"type": "command", "command": line}
        machine.settings.write_text(json.dumps(kept))


async def replied(kernel: Kernel, machine: Machine) -> str:
    made = await call(
        kernel,
        "kernel.sessions.create",
        harness="claude-code",
        place="local",
        folder=str(machine.work),
        use_defaults=False,
    )
    await call(kernel, "kernel.sessions.send", id=made["id"], text="Hello")
    await chat(kernel, made["id"], 2, messages_only=True)
    id: str = made["id"]
    return id


async def gone(kernel: Kernel, id: str) -> dict[str, Any] | None:
    """What the session shows once it shows nothing, or after ten seconds."""
    shown: dict[str, Any] | None = {}
    with anyio.move_on_after(10):
        while shown is not None:
            await anyio.sleep(0.1)
            shown = (await call(kernel, "kernel.sessions.get", id=id)).get("context")
    return shown


async def test_on_auto_claude_code_s_own_share_shows_from_the_first_reply_until_a_compaction(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    on_auto(machine)
    kernel = Kernel(machine.data)
    async with kernel.running():
        made = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(machine.work),
            use_defaults=False,
        )
        id = made["id"]
        before = await context(kernel, id)
        await call(kernel, "kernel.sessions.send", id=id, text="Hello")
        await chat(kernel, id, 2, messages_only=True)
        shown = await context(kernel, id, share=15)
        # Why: the stand-in writes the reply and runs the status line before its Stop hook,
        # so the share may show while the session is still working, and a compaction given
        # then waits for the agent to be idle.
        await state(kernel, id, "idle")
        compacted = await change(kernel, id, "compaction", "now")
        after = await gone(kernel, id)
        command = stored_command(machine.data, id)

    launch = json.loads(await anyio.Path(command[command.index("--settings") + 1]).read_text())
    assert before is None
    assert shown is not None
    assert (shown["used"], shown["share"], shown["shareOf"]) == (60, 15, "compaction")
    assert (shown["window"], shown["limit"]) == (None, None)
    assert compacted["outcome"] == "applied"
    assert after is None
    assert command.count("--settings") == 1
    assert set(launch) >= {"hooks", "statusLine"}
    assert (machine.home / PRINTED).read_text() == ""


async def test_before_2_1_336_the_share_is_of_the_model_s_whole_window(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    on_auto(machine, version="2.1.335")
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await replied(kernel, machine)
        shown = await context(kernel, id, shareOf="window")

    assert shown is not None
    assert (shown["used"], shown["share"], shown["window"]) == (60, 0, None)


async def test_the_person_s_own_status_line_is_still_printed(claude_machine: Machine) -> None:
    machine = claude_machine
    own = "python3 -c \"import json, sys; print('My line', json.load(sys.stdin)['version'])\""
    on_auto(machine, line=own)
    kept = machine.digest()
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await replied(kernel, machine)
        shown = await context(kernel, id, share=15)

    assert shown is not None
    assert (machine.home / PRINTED).read_text() == "My line 2.1.339\n"
    assert machine.digest() == kept


async def test_with_compaction_turned_off_no_share_shows(claude_machine: Machine) -> None:
    machine = claude_machine
    on_auto(machine)
    kept = json.loads(machine.settings.read_text())
    kept["env"]["DISABLE_AUTO_COMPACT"] = "1"
    machine.settings.write_text(json.dumps(kept))
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await replied(kernel, machine)
        await anyio.sleep(2)
        shown = await context(kernel, id)

    assert shown is None


@pytest.mark.parametrize("line", ["exit 7", "./no-such-status-line", "sleep 0.1; kill -9 $$"])
async def test_a_status_line_of_the_person_s_that_fails_harms_nothing(
    claude_machine: Machine, line: str
) -> None:
    machine = claude_machine
    on_auto(machine, line=line)
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await replied(kernel, machine)
        shown = await context(kernel, id, share=15)
        events = await chat(kernel, id, 2, messages_only=True)

    assert shown is not None
    assert shown["shareOf"] == "compaction"
    assert events[-1][1] == "Echo: Hello"
    assert (machine.home / PRINTED).read_text() == ""

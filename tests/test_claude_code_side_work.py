"""What Claude Code does beside its answers, in the stand-in through the public API: a
compaction it begins by itself shown under way, whoever asked nothing, then said once in the
chat with how it began, the sizes its boundary names and how long it took, and nothing left
under way once it ended. The harness contract checks the same on the plugin's readings, with
work in the background (`qoqpit.testing.harness_side_work`)."""

from typing import Any

import anyio

from qoqpit.kernel.core import Kernel
from tests.test_claude_code_changes import created
from tests.test_claude_code_local import Machine, machine
from tests.test_claude_code_local import pytestmark as claude_marks
from tests.test_codex_local import call, chat, state

pytestmark = claude_marks
claude_machine = machine


async def work_of(kernel: Kernel, id: str) -> dict[str, Any]:
    """What the session shows its agent doing beside its answers, once it shows something."""
    with anyio.fail_after(10):
        while (work := (await call(kernel, "kernel.sessions.get", id=id)).get("work")) is None:  # noqa: ASYNC110 - poll the public API
            await anyio.sleep(0.1)
    shown: dict[str, Any] = work
    return shown


async def test_a_compaction_claude_code_begins_by_itself_shows_then_is_said_once(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine, use_defaults=False)
        await call(kernel, "kernel.sessions.send", id=id, text="compact by yourself")
        under = await work_of(kernel, id)
        await chat(kernel, id, 5)
        after = await state(kernel, id, "idle")
        events = (await call(kernel, "kernel.sessions.chat", id=id))["events"]

    assert under["compacting"]["trigger"] == "auto"
    assert "background" not in under
    assert "work" not in after
    notices = [event["text"] for event in events if event["kind"] == "notice"]
    compactions = [notice for notice in notices if notice.startswith("Compacted")]
    assert compactions == ["Compacted automatically · 60 → 12 tokens · took 2s"]
    keyed = [event for event in events if event["text"] == compactions[0]]
    assert keyed[0]["id"].startswith("notice-compaction-")

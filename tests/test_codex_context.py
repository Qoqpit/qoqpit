"""How full a Codex conversation is, in the stand-in: the input of the newest request, the
window Codex names with it and the limit it compacts at, the 350k a new session starts with
below nine tenths of that window and no change of it later, and `/compact` asked for through
the public API, which waits while the agent works and ends with what the compaction left."""

from typing import Any

import anyio

from qoqpit.kernel.core import Kernel
from tests.test_codex_changes import change, created, settled
from tests.test_codex_local import Machine, call, machine, state
from tests.test_codex_local import pytestmark as codex_marks

pytestmark = codex_marks
codex_machine = machine


async def context(kernel: Kernel, id: str, used: int) -> dict[str, Any] | None:
    """What the session shows, once it holds `used` tokens or ten seconds have passed."""
    shown = None
    with anyio.move_on_after(10):
        while shown is None or shown["used"] != used:
            await anyio.sleep(0.1)
            shown = (await call(kernel, "kernel.sessions.get", id=id)).get("context")
    return shown


async def test_codex_shows_its_context_and_compacts_once_idle_with_what_it_left(
    codex_machine: Machine,
) -> None:
    machine = codex_machine
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        first = await context(kernel, id, 60)
        kinds = (await call(kernel, "kernel.sessions.changes", id=id))["kinds"]
        await call(kernel, "kernel.sessions.send", id=id, text="work on it")
        await state(kernel, id, "working")
        waiting = await change(kernel, id, "compaction", "now")
        await anyio.sleep(1)
        early = rollout(machine).count('"type": "compacted"')
        await call(kernel, "kernel.sessions.stop", id=id)
        done = await settled(kernel, id)
        with anyio.fail_after(30):
            while (last := (await call(kernel, "kernel.sessions.changes", id=id))["last"]) is None:  # noqa: ASYNC110 - poll the public API
                await anyio.sleep(0.1)
        left = await context(kernel, id, 14)
        events = (await call(kernel, "kernel.sessions.chat", id=id))["events"]

    assert first is not None
    assert (first["window"], first["limit"]) == (475_000, 350_000)
    assert "compact" not in kinds, "Codex takes its limit at the start only, offered no later"
    assert (waiting["outcome"], early) == ("waiting", 0)
    assert done["waiting"] == []
    assert (last["outcome"], last["before"], last["after"]) == ("applied", 60, 14)
    assert left is not None
    assert left["window"] == 475_000
    notices = [event["text"] for event in events if event["kind"] == "notice"]
    assert notices[-1].startswith("Compacted on request · context <1% → <1% · took ")


def rollout(machine: Machine) -> str:
    files = sorted((machine.home / ".codex" / "sessions").rglob("rollout-*.jsonl"))
    return files[0].read_text() if files else ""

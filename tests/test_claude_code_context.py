"""How full a Claude Code conversation is, in the stand-in: the tokens of its newest reply,
the window once Claude Code was given one, at its start or later, a later one in place of the
one it started with, and before that only Claude Code's own share, and `/compact` asked for
through the public API with the sizes its boundary names, said once although Claude Code also
reports it, or the error it gives instead."""

import json
from typing import Any

import anyio

from qoqpit.kernel.core import Kernel
from tests.sessions import newest_reply
from tests.test_claude_code_changes import change, created, made
from tests.test_claude_code_local import Machine, machine
from tests.test_claude_code_local import pytestmark as claude_marks
from tests.test_codex_local import call, chat, state

pytestmark = claude_marks
claude_machine = machine
SONNET = "claude-sonnet-5-5"


async def context(kernel: Kernel, id: str, **expected: object) -> dict[str, Any] | None:
    """What the session shows, once its figures are those `expected` or ten seconds have
    passed; with none expected, after two seconds."""
    if not expected:
        await anyio.sleep(2)
    shown: dict[str, Any] | None = (await call(kernel, "kernel.sessions.get", id=id)).get("context")
    with anyio.move_on_after(10):
        while expected and (shown is None or any(shown[k] != v for k, v in expected.items())):
            await anyio.sleep(0.1)
            shown = (await call(kernel, "kernel.sessions.get", id=id)).get("context")
    return shown


async def test_a_window_set_after_the_start_shows_in_place_of_the_one_it_started_with(
    claude_machine: Machine,
) -> None:
    """A new session starts at 400k (`--autocompact`); Change the limit to 200k, which Claude
    Code keeps in its settings, then shows 200k."""
    machine = claude_machine
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        await change(kernel, id, "model", f"{SONNET}[1m]")
        await call(kernel, "kernel.sessions.send", id=id, text="After")
        await chat(kernel, id, 4, messages_only=True)
        await newest_reply(kernel, id, (SONNET, "high"))
        started = await context(kernel, id, window=400_000)
        changed = await made(kernel, id, "compact", "200k")
        given = await context(kernel, id, window=200_000)

    assert started is not None
    assert (started["window"], started["limit"]) == (400_000, 367_000)
    assert changed["outcome"] == "applied"
    assert given is not None
    assert (given["window"], given["limit"]) == (200_000, 167_000)


async def test_claude_code_shows_its_window_once_given_one_and_compacts_when_asked(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine, use_defaults=False)
        await change(kernel, id, "model", f"{SONNET}[1m]")
        await call(kernel, "kernel.sessions.send", id=id, text="After")
        await chat(kernel, id, 4, messages_only=True)
        await newest_reply(kernel, id, (SONNET, "high"))
        on_auto = await context(kernel, id)
        await change(kernel, id, "compact", "200k")
        given = await context(kernel, id, window=200_000)
        compacted = await change(kernel, id, "compaction", "now")
        left = await context(kernel, id, used=12)
        events = (await call(kernel, "kernel.sessions.chat", id=id))["events"]

    windows = json.loads(machine.settings.read_text())["modelSettings"]
    assert on_auto is not None
    assert (on_auto["window"], on_auto["share"], on_auto["shareOf"]) == (None, 0, "compaction")
    assert windows == {SONNET: {"autoCompactWindow": 200_000}}
    assert given is not None
    assert (given["used"], given["window"], given["limit"]) == (60, 200_000, 167_000)
    assert (given["share"], given["shareOf"]) == (60 * 100 // 200_000, "compaction")
    assert compacted["outcome"] == "applied"
    assert (compacted["state"]["last"]["before"], compacted["state"]["last"]["after"]) == (60, 12)
    assert left is not None
    assert left["window"] == 200_000
    notices = [event["text"] for event in events if event["kind"] == "notice"]
    compactions = [notice for notice in notices if notice.startswith("Compacted")]
    assert len(compactions) == 1
    assert compactions[0].startswith("Compacted on request · context <1% → <1% · took ")


async def test_a_window_chosen_at_the_start_shows_from_the_first_reply(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    kernel = Kernel(machine.data)
    async with kernel.running():
        made = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(machine.work),
            compact="400k",
        )
        await call(kernel, "kernel.sessions.send", id=made["id"], text="Hello")
        await chat(kernel, made["id"], 2, messages_only=True)
        shown = await context(kernel, made["id"], window=400_000)

    assert shown is not None
    assert (shown["used"], shown["window"], shown["limit"]) == (60, 400_000, 367_000)


async def test_claude_code_refuses_to_compact_without_a_reply_and_says_why(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    kernel = Kernel(machine.data)
    async with kernel.running():
        made = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(machine.work),
            permissionMode="manual",
        )
        id = made["id"]
        early = await change(kernel, id, "compaction", "now")
        await call(kernel, "kernel.sessions.send", id=id, text="work on it")
        await state(kernel, id, "working")
        await call(kernel, "kernel.sessions.stop", id=id)
        await state(kernel, id, "idle")
        await chat(kernel, id, 1, messages_only=True)
        refused = await change(kernel, id, "compaction", "now")
        shown = await call(kernel, "kernel.sessions.get", id=id)

    assert (early["outcome"], early["reason"]) == (
        "refused",
        "There is no conversation to compact yet.",
    )
    assert (refused["outcome"], refused["reason"]) == (
        "refused",
        "Claude Code said: Error: No messages to compact",
    )
    assert "context" not in shown

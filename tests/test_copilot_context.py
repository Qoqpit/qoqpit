"""How full a Copilot conversation is, in the stand-in: the input of the newest request and
the prompt budget Copilot names with it, and `/compact` asked for through the public API with
the tokens its log says it left; a failed compaction says why."""

import json
import runpy
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Change, ChangeOutcome
from qoqpit.kernel.plugins import BUILT_IN
from tests.test_copilot_changes import change, copilot, created
from tests.test_copilot_changes import pytestmark as copilot_marks

pytestmark = copilot_marks
EVENTS = runpy.run_path(str(BUILT_IN / "copilot" / "events.py"))
COMPACTION = Change("compaction", "now", None, None, ())


async def context(kernel: Kernel, id: str, used: int) -> dict[str, Any] | None:
    """What the session shows, once it holds `used` tokens or ten seconds have passed."""
    shown = None
    with anyio.move_on_after(10):
        while shown is None or shown["used"] != used:
            await anyio.sleep(0.1)
            shown = (await kernel.call("kernel.sessions.get", {"id": id})).get("context")
    return shown


async def test_copilot_shows_its_context_and_compacts_with_what_it_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with copilot(tmp_path, monkeypatch) as kernel:
        id = await created(kernel, tmp_path)
        first = await context(kernel, id, 60)
        compacted = await change(kernel, id, "compaction", "now")
        left = await context(kernel, id, 16)
        events = (await kernel.call("kernel.sessions.chat", {"id": id}))["events"]
        made = await kernel.call(
            "kernel.sessions.create",
            {"place": "local", "folder": str(tmp_path / "work"), "harness": "copilot"},
        )
        early = await change(kernel, made["id"], "compaction", "now")

    assert (early["outcome"], early["reason"]) == (
        "refused",
        "There is no conversation to compact yet.",
    )
    assert first is not None
    assert (first["window"], first["limit"]) == (922_000, 737_600)
    last = compacted["state"]["last"]
    assert (compacted["outcome"], last["before"], last["after"]) == ("applied", 60, 16)
    assert left is not None
    assert left["window"] == 922_000
    notices = [event["text"] for event in events if event["kind"] == "notice"]
    assert notices[-1].startswith("Compacted the conversation on request from 60 to 16 tokens in ")


def line(kind: str, data: dict[str, Any]) -> bytes:
    entry = {"type": kind, "id": kind, "timestamp": "2026-12-08T10:00:00Z", "data": data}
    return json.dumps(entry).encode()


async def test_a_compaction_copilot_could_not_make_says_why() -> None:
    log = EVENTS["Log"](lambda _event: None)
    log.take(line("session.usage_record", {"usage": {"inputTokens": 900, "maxPromptTokens": 1000}}))
    log.expect()
    failed = {"success": False, "error": {"message": "The summary could not be written."}}
    log.take(line("session.compaction_complete", failed))
    outcome = await log.finished(COMPACTION, ChangeOutcome("applied"), lambda: False)
    measured = await log.context()

    assert (outcome.result, outcome.reason) == (
        "refused",
        "GitHub Copilot said: The summary could not be written.",
    )
    assert (measured.used, measured.window, measured.limit) == (900, 1000, 800)

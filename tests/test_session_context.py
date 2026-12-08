"""How full a session's conversation is shows once its harness reads both figures, follows
them live and outlasts a restart; a compaction asked for from the page waits while the agent
works, keeps its place among the person's messages, shows while it runs and says its outcome."""

from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_context import Context
from qoqpit.kernel.harnesses import ChangeOutcome, Usage
from qoqpit.testing.fake_harness import COMPACTS, FakeHarness, Finishes, Says, Takes
from tests.sessions import create, received, refusal
from tests.test_model_sources import running
from tests.test_session_changes import change, notices, until_done

pytestmark = pytest.mark.anyio
CHANGED = "kernel.sessions.changed"


def compacting() -> FakeHarness:
    return FakeHarness(
        capabilities=COMPACTS,
        answer=lambda text: [Says(f"Echo: {text}", Usage(f"r-{text}", "fake-small")), Finishes()],
    )


async def shown(kernel: Kernel, id: str, used: int | None) -> dict[str, Any] | None:
    """The context the session shows, once it holds `used` tokens or five seconds have
    passed; with None, after a moment."""
    context = None
    with anyio.move_on_after(5 if used is not None else 0.5):
        while context is None or context["used"] != used:
            await anyio.sleep(0.02)
            context = (await kernel.call("kernel.sessions.get", {"id": id})).get("context")
    return context


async def working(kernel: Kernel, id: str) -> None:
    with anyio.fail_after(5):
        while (await kernel.call("kernel.sessions.get", {"id": id}))["state"] != "working":  # noqa: ASYNC110 - poll the public API
            await anyio.sleep(0.02)


async def test_the_context_shows_only_with_both_figures_and_follows_each_reply() -> None:
    harness = compacting()
    async with running(None, harness) as kernel:
        watcher = Connection()
        kernel.events.subscribe(watcher, [CHANGED], None)
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.measured = Context(30_000, None)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        guessed = await shown(kernel, id, None)
        session.measured = Context(41_400, 200_000, 167_000)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Again"})
        first = await shown(kernel, id, 41_400)
        session.measured = Context(90_000, 200_000, 167_000)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "More"})
        newer = await shown(kernel, id, 90_000)
        events = [event["payload"].get("context") for event in received(watcher)]

    assert guessed is None
    assert first is not None
    assert (first["used"], first["window"], first["limit"]) == (41_400, 200_000, 167_000)
    assert newer is not None
    assert (newer["used"], newer["window"], newer["limit"]) == (90_000, 200_000, 167_000)
    assert {(e["used"], e["window"]) for e in events if e} == {(41_400, 200_000), (90_000, 200_000)}


async def test_without_a_window_the_program_s_own_share_shows_with_what_it_is_of() -> None:
    harness = compacting()
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.measured = Context(45_943, None, share=11, share_of=None)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        unsaid = await shown(kernel, id, None)
        session.measured = Context(45_943, None, share=11, share_of="compaction")
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Again"})
        reported = await shown(kernel, id, 45_943)

    assert unsaid is None
    assert reported is not None
    assert (reported["window"], reported["limit"]) == (None, None)
    assert (reported["share"], reported["shareOf"]) == (11, "compaction")


async def test_the_context_outlasts_a_restart_of_the_kernel(tmp_path: Path) -> None:
    harness = compacting()
    async with running(tmp_path, harness) as kernel:
        id = (await create(kernel))["id"]
        harness.session(id).measured = Context(12_000, 400_000)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        before = await shown(kernel, id, 12_000)
    harness.session(id).measured = None
    async with running(tmp_path, harness) as kernel:
        after = (await kernel.call("kernel.sessions.get", {"id": id})).get("context")

    assert before is not None
    assert after == before
    assert after["limit"] == after["window"] == 400_000


async def test_a_compaction_waits_while_the_agent_works_and_keeps_its_place() -> None:
    harness = FakeHarness(capabilities=COMPACTS)
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.outcomes = [ChangeOutcome("applied", before=120_000, after=20_500)]
        options = await kernel.call("kernel.sessions.changes", {"id": id})
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Before"})
        session.play(Takes("Before"))
        await working(kernel, id)
        waiting = await change(kernel, id, "compaction", "now")
        await kernel.call("kernel.sessions.send", {"id": id, "text": "After"})
        await anyio.sleep(0.3)
        held = (list(session.received), list(session.changed))
        session.play(Says("Done.", Usage("r-1", "fake-small")), Finishes())
        done = await until_done(kernel, id)
        with anyio.fail_after(5):
            while "After" not in session.received:  # noqa: ASYNC110 - poll the fake's record
                await anyio.sleep(0.02)
        said = await notices(kernel, id)

    assert options["kinds"] == ["model", "effort", "compact", "compaction"]
    assert (waiting["outcome"], waiting["reason"]) == ("waiting", "Waits until the agent is idle.")
    assert [(w["kind"], w["label"]) for w in waiting["state"]["waiting"]] == [
        ("compaction", "Compact now")
    ]
    assert held == (["Before"], [])
    assert [(c.kind, c.value) for c in session.changed] == [("compaction", "now")]
    assert session.received == ["Before", "After"]
    assert (done["last"]["before"], done["last"]["after"]) == (120_000, 20_500)
    assert said == [
        "Compacted the conversation on request from 120k to 20.5k tokens in under a second."
    ]


async def test_a_compaction_under_way_is_shown_and_a_refusal_says_why() -> None:
    harness = FakeHarness(capabilities=COMPACTS)
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.holding = anyio.Event()
        session.outcomes = [ChangeOutcome("refused", "There is nothing to compact yet.")]
        answers: list[dict[str, Any]] = []
        async with anyio.create_task_group() as group:

            async def ask() -> None:
                answers.append(await change(kernel, id, "compaction", "now"))

            group.start_soon(ask)
            with anyio.fail_after(5):
                making = await kernel.call("kernel.sessions.changes", {"id": id})
                while making["making"] is None:
                    await anyio.sleep(0.02)
                    making = await kernel.call("kernel.sessions.changes", {"id": id})
            session.holding.set()
        after = await kernel.call("kernel.sessions.changes", {"id": id})
        said = await notices(kernel, id)

    assert [w["kind"] for w in making["waiting"]] == ["compaction"]
    assert (making["making"]["kind"], making["making"]["label"]) == ("compaction", "Compact now")
    assert making["making"]["reason"] == "The agent is compacting the conversation."
    assert making["making"]["since"] >= making["making"]["at"]
    assert (answers[0]["outcome"], answers[0]["reason"]) == (
        "refused",
        "There is nothing to compact yet.",
    )
    assert after["making"] is None
    assert "before" not in after["last"]
    assert said == ["The conversation was not compacted: There is nothing to compact yet."]


async def test_a_waiting_compaction_can_be_withdrawn_and_only_now_is_offered() -> None:
    harness = FakeHarness(capabilities=COMPACTS)
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.play(Takes("Busy"))
        await working(kernel, id)
        await change(kernel, id, "compaction", "now")
        withdrawn = await kernel.call(
            "kernel.sessions.withdrawChange", {"id": id, "kind": "compaction"}
        )
        later = await refusal(
            kernel, "kernel.sessions.change", {"id": id, "kind": "compaction", "value": "soon"}
        )
        session.play(Finishes())
        await anyio.sleep(0.5)

    assert withdrawn["waiting"] == []
    assert session.changed == []
    assert later.code == INVALID_PARAMS
    assert later.data == {"kind": "compaction", "value": "soon", "offered": ["now"]}

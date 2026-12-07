"""A session shows the reasoning effort of its newest reply, as its harness records it."""

from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.sessions import CHANGED, Shown, create, listed, newest_reply, received
from tests.test_model_sources import running

pytestmark = pytest.mark.anyio


async def answer(kernel: Kernel, harness: FakeHarness, id: str, usage: Usage) -> Shown:
    harness.session(id).play(Takes("Hi"), Says("Hi.", usage), Finishes())
    return await newest_reply(kernel, id, (usage.model, usage.effort))


async def test_the_effort_of_the_newest_reply_is_published_kept_and_never_carried_over(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness) as kernel:
        watcher = Connection()
        kernel.events.subscribe(watcher, [CHANGED], None)
        session = await create(kernel)
        id = session["id"]
        high = await answer(kernel, harness, id, Usage("r1", "fake-large", effort="high"))
        published = [event["payload"]["effort"] for event in received(watcher)]
    async with running(tmp_path, harness) as kernel:
        kept = await listed(kernel)
        unrecorded = await answer(kernel, harness, id, Usage("r2", "fake-large"))
    async with running(tmp_path, harness) as kernel:
        after = await listed(kernel)

    assert session["effort"] is None
    assert high == ("fake-large", "high")
    assert "high" in published
    assert (kept[0]["answered"], kept[0]["effort"]) == high
    assert unrecorded == ("fake-large", None)
    assert (after[0]["answered"], after[0]["effort"]) == unrecorded


async def test_a_subagent_s_reply_does_not_change_the_effort_shown() -> None:
    harness = FakeHarness()
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        await answer(kernel, harness, id, Usage("r1", "fake-small", effort="low"))
        worker = Usage("w1", "fake-large", effort="max", is_subagent=True)
        harness.session(id).play(Takes("More"), Says("Delegated.", worker), Finishes())
        with anyio.fail_after(5):
            while not (await kernel.call("kernel.usage.get", {"id": id}))["models"][1:]:  # noqa: ASYNC110 - poll the public API
                await anyio.sleep(0.01)
        shown = await kernel.call("kernel.sessions.get", {"id": id})

    assert (shown["answered"], shown["effort"]) == ("fake-small", "low")

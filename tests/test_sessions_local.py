"""A session in the local place, whose terminal is a real tmux one on the test's socket."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Capabilities
from qoqpit.kernel.places import PLACES, Place
from qoqpit.testing.fake_harness import FakeHarness
from tests.places import kernel_place, own_tmux

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def running(data: Path, harness: FakeHarness) -> AsyncIterator[tuple[Kernel, Place]]:
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    async with kernel.running():
        yield kernel, kernel.contributions.of(PLACES)["local"].implementation


async def test_a_local_session_outlives_the_kernel_and_resumes_after_its_agent_stopped(
    tmp_path: Path,
) -> None:
    data, work = tmp_path / "data", tmp_path / "work"
    work.mkdir()
    harness = FakeHarness(capabilities=Capabilities(terminal=True, resume=True, reports_state=True))
    harness.program = ["sh", "-c", "exec cat"]
    with own_tmux(data):
        async with running(data, harness) as (kernel, place):
            params = {"harness": "fake", "place": "local", "folder": str(work)}
            session = await kernel.call("kernel.sessions.create", params)
            id = {"id": session["id"]}
            assert [(t.name, t.alive) for t in await place.terminals()] == [
                (session["terminal"], True)
            ]

        kept = data / "sessions.json"
        saved = json.loads(kept.read_text())
        saved["sessions"][0].pop("runInProot")
        saved["sessions"][0].pop("prootHome")
        kept.write_text(json.dumps(saved))

        async with running(data, harness) as (kernel, place):
            resumed = await kernel.call("kernel.sessions.get", id)
            assert resumed["state"] == "idle"
            assert resumed["runInProot"] is False
            off = {"key": "kernel.sessions.autoResume", "value": False}
            await kernel.call("kernel.settings.set", off)
        async with kernel_place(data) as place:
            await place.end(session["terminal"])

        async with running(data, harness) as (kernel, place):
            interrupted = await kernel.call("kernel.sessions.get", id)
            resumed = await kernel.call("kernel.sessions.resume", id)
            alive = [(t.name, t.alive) for t in await place.terminals()]
            await kernel.call("kernel.sessions.end", id)

            assert (interrupted["state"], interrupted["reason"]) == (
                "interrupted",
                "the agent stopped",
            )
            assert (resumed["state"], resumed["conversation"]) == ("idle", session["conversation"])
            assert alive == [(session["terminal"], True)]
            assert await place.terminals() == []

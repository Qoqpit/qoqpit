"""Restoring an earlier version of a note through the public API: its content becomes the
newest version, written by the person, with the title kept and no version removed;
refused when the note moved on since the version the person saw as current, also
against a write at the same time; and the sessions that hold the note told once."""

from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.notes import restored
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.messages import answering, key, place
from tests.sessions import create, refusal, running
from tests.test_note_person import PLAN, a_minute_later, given, notes, told

pytestmark = pytest.mark.anyio


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def harness() -> FakeHarness:
    return answering()


def shape(versions: dict[str, Any]) -> list[tuple[int, str | None, bool]]:
    return [(v["version"], v["writer"], v["person"]) for v in versions["versions"]]


async def test_a_restored_version_is_the_persons_newest_and_holders_are_told_once(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        worker = (await create(kernel, place="local", name="Worker"))["id"]
        mine = key(local, planner)
        await notes(kernel, "create", key=mine, title="Plan", content=PLAN)
        await notes(kernel, "attach", id="plan", session=worker)
        await notes(kernel, "write", key=mine, id="plan", content="<p>Two.</p>", base=1)
        await notes(kernel, "rename", id="plan", title="Plan, renamed")
        a_minute_later(kernel)

        back = await notes(kernel, "restore", id="plan", version=1, base=2)

        assert (back["version"], back["writer"], back["person"]) == (3, None, True)
        assert (back["content"], back["title"]) == (PLAN, "Plan, renamed")
        assert await notes(kernel, "get", id="plan") == back
        assert shape(await notes(kernel, "versions", id="plan")) == [
            (1, planner, False),
            (2, planner, False),
            (3, None, True),
        ]
        assert (await notes(kernel, "get", id="plan", version=2))["content"] == "<p>Two.</p>"
        notice = restored(await kernel.notes.read("plan", None), 1)
        assert notice == (
            '[The person restored version 1 of the note "Plan, renamed" (plan); it is at '
            'version 3. Show it with "$QOQPIT_MESSAGES/qoqpit-note" show plan before you '
            "write it again.]"
        )
        assert await given(harness, planner, 1) == await given(harness, worker, 1) == [notice]

    async with running(tmp_path, harness, local) as kernel:
        assert (await notes(kernel, "get", id="plan"))["content"] == PLAN
        assert len((await notes(kernel, "versions", id="plan"))["versions"]) == 3


async def test_a_restore_is_refused_when_the_note_moved_on_or_the_version_is_not_there(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        mine = key(local, planner)
        await notes(kernel, "create", key=mine, title="Plan", content=PLAN)
        await notes(kernel, "write", key=mine, id="plan", content="<p>Two.</p>", base=1)
        await notes(kernel, "write", key=mine, id="plan", content="<p>Three.</p>", base=2)

        stale = await refusal(
            kernel, "kernel.notes.restore", {"id": "plan", "version": 1, "base": 2}
        )
        current = await refusal(
            kernel, "kernel.notes.restore", {"id": "plan", "version": 3, "base": 3}
        )
        missing = await refusal(
            kernel, "kernel.notes.restore", {"id": "plan", "version": 9, "base": 3}
        )
        unknown = await refusal(
            kernel, "kernel.notes.restore", {"id": "none", "version": 1, "base": 1}
        )

        assert stale.data["version"] == "3"
        assert stale.data["reason"].startswith("the note plan was written again after version 2")
        assert current.data["reason"] == "version 3 is the note's current version"
        assert missing.data["reason"] == "version 9 of the note is not kept; it is at version 3"
        assert unknown.message == "Unknown note"
        note = await notes(kernel, "get", id="plan")
        assert (note["version"], note["content"]) == (3, "<p>Three.</p>")
        assert len((await notes(kernel, "versions", id="plan"))["versions"]) == 3
        await anyio.sleep(0.1)
        assert told(harness, planner) == []


async def test_of_a_restore_and_a_write_based_on_one_version_at_once_only_one_is_kept(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        mine = key(local, planner)
        await notes(kernel, "create", key=mine, title="Plan", content=PLAN)
        await notes(kernel, "write", key=mine, id="plan", content="<p>Two.</p>", base=1)
        outcomes: dict[str, str] = {}

        async def attempt(name: str, method: str, params: dict[str, Any]) -> None:
            try:
                await notes(kernel, method, **params)
                outcomes[name] = "kept"
            except RpcError as error:
                outcomes[name] = error.data["reason"].split(":")[0]

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(attempt, "restore", "restore", {"id": "plan", "version": 1, "base": 2})
            write = {"key": mine, "id": "plan", "content": "<p>Agent.</p>", "base": 2}
            tasks.start_soon(attempt, "write", "write", write)

        assert sorted(outcomes.values()) == [
            "kept",
            "the note plan was written again after version 2",
        ]
        note = await notes(kernel, "get", id="plan")
        winner = PLAN if outcomes["restore"] == "kept" else "<p>Agent.</p>"
        assert (note["version"], note["content"]) == (3, winner)
        assert [v["version"] for v in (await notes(kernel, "versions", id="plan"))["versions"]] == [
            1,
            2,
            3,
        ]

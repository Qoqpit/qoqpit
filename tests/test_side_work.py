"""What the kernel makes of a harness's side work (`qoqpit.kernel.side_work`), with the fake
harness: a compaction the agent began by itself in the session's info while it runs, then
one notice in the chat with its shares of the context and its time, not given again after
a restart, nor for one that ended long before the kernel followed the session; work left in
the background after the answer, each with its own start, while the session is idle; and
nothing published while nothing changes."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_context import Context
from qoqpit.kernel.harness_side_work import Compaction, SideWork
from qoqpit.kernel.harnesses import Usage
from qoqpit.kernel.session_records import now
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from qoqpit.testing.side_work_steps import (
    BeginsCompacting,
    Compacts,
    EndsInBackground,
    StartsInBackground,
)
from tests.sessions import create, received
from tests.test_model_sources import running

pytestmark = pytest.mark.anyio
CHANGED = "kernel.sessions.changed"
WINDOW, LIMIT = 200_000, 167_000
QUIET = 1.5
"""Seconds in which the kernel reads the side work more than once."""


async def info(kernel: Kernel, id: str) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call("kernel.sessions.get", {"id": id})
    return found


async def until_info(kernel: Kernel, id: str, check: Any) -> dict[str, Any]:
    with anyio.fail_after(5):
        while not check(shown := await info(kernel, id)):  # noqa: ASYNC110 - poll the public API
            await anyio.sleep(0.05)
    return shown


async def notices(kernel: Kernel, id: str) -> list[tuple[str, str]]:
    chat = await kernel.call("kernel.sessions.chat", {"id": id})
    return [(e["id"], e["text"]) for e in chat["events"] if e["kind"] == "notice"]


def work(shown: dict[str, Any]) -> dict[str, Any]:
    return shown.get("work") or {}


def tasks(shown: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = work(shown).get("background", [])
    return found


def usage(reply: str) -> Usage:
    return Usage(reply, "fake-small")


async def test_a_compaction_by_itself_shows_while_it_runs_then_one_notice(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.measured = Context(164_000, WINDOW, LIMIT)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        session.play(Takes("Hi"), Says("Hi.", usage("r1")), Finishes())
        await until_info(kernel, id, lambda shown: shown.get("context") is not None)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Add the table"})
        session.play(Takes("Add the table"), BeginsCompacting("auto"))
        under = await until_info(kernel, id, lambda shown: "compacting" in work(shown))
        session.measured = Context(42_000, WINDOW, LIMIT)
        session.play(Compacts(164_000, 42_000), Says("Added.", usage("r2")), Finishes())
        done = await until_info(kernel, id, lambda shown: not work(shown))
        with anyio.fail_after(5):
            while not (told := await notices(kernel, id)):  # noqa: ASYNC110 - poll the public API
                await anyio.sleep(0.05)
        await anyio.sleep(QUIET)
        again = await notices(kernel, id)

    async with running(tmp_path, harness) as kernel:
        await until_info(kernel, id, lambda shown: shown["state"] == "idle")
        await anyio.sleep(QUIET)
        restarted = await notices(kernel, id)

    assert work(under)["compacting"]["trigger"] == "auto"
    assert work(under)["compacting"]["since"]
    assert done["state"] == "idle"
    assert told == again == restarted
    [(key, text)] = told
    assert key.startswith("notice-compaction-")
    assert text.startswith("Compacted automatically · context 82% → 21% · took ")


async def test_one_that_ended_before_the_kernel_followed_the_session_gets_no_notice(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        session.play(Takes("Hi"), Says("Hi.", usage("r1")), Finishes())
        await until_info(kernel, id, lambda shown: shown["state"] == "idle")

    ended = now() - timedelta(minutes=5)
    old = Compaction("old", "auto", ended - timedelta(seconds=14), ended, 150_000, 20_000)
    session.work = SideWork(old)
    async with running(tmp_path, harness) as kernel:
        watcher = Connection()
        kernel.events.subscribe(watcher, [CHANGED], None)
        await until_info(kernel, id, lambda shown: shown["state"] == "idle")
        await anyio.sleep(QUIET)
        told = await notices(kernel, id)
        changed = [e["payload"]["work"] for e in received(watcher) if e["payload"].get("work")]

    assert told == []
    assert changed == []


async def test_work_left_in_the_background_shows_with_its_time_while_the_agent_is_idle() -> None:
    harness = FakeHarness()
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Compare"})
        session.play(
            Takes("Compare"),
            StartsInBackground("command", "npm run compare-builds", "b1", usage("r1")),
            StartsInBackground("subagent", "Check the build times", "b2", usage("r2")),
            Says("Started.", usage("r3")),
            Finishes(),
        )
        both = await until_info(kernel, id, lambda shown: len(tasks(shown)) == 2)
        state = (await info(kernel, id))["state"]
        watcher = Connection()
        kernel.events.subscribe(watcher, [CHANGED], None)
        await anyio.sleep(QUIET)
        quiet = [event["payload"].get("work") for event in received(watcher)]
        session.play(EndsInBackground("b1"))
        one = await until_info(kernel, id, lambda shown: len(tasks(shown)) == 1)
        session.play(EndsInBackground("b2"))
        none = await until_info(kernel, id, lambda shown: not work(shown))

    assert state == "idle"
    assert [(task["id"], task["kind"], task["label"]) for task in tasks(both)] == [
        ("b1", "command", "npm run compare-builds"),
        ("b2", "subagent", "Check the build times"),
    ]
    assert all(task["since"] for task in tasks(both))
    assert "compacting" not in work(both)
    assert all(each == both["work"] for each in quiet)
    assert [task["id"] for task in tasks(one)] == ["b2"]
    assert none.get("work") is None

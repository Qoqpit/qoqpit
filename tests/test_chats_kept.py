"""A session's conversation as the kernel keeps it: after a restart, after its end,
without its harness, until it is removed."""

import json
import logging
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.testing.fake_harness import (
    Calls,
    FakeHarness,
    Finishes,
    Interrupted,
    Returns,
    Says,
    Takes,
)
from qoqpit.testing.places import FakePlace
from tests.chats import changes, chat, send, subscribed, texts, usage
from tests.sessions import IN_A_TERMINAL, create, refusal, running

pytestmark = pytest.mark.anyio


async def test_a_conversation_reads_the_same_after_a_restart_and_is_not_sent_again(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session, other = await create(kernel), await create(kernel)
        agent = harness.session(session["id"])
        await send(kernel, session["id"], "Fix it.", from_session=other["id"])
        agent.play(Takes("Fix it."), Says("Fixing.", usage("r1")))
        await anyio.wait_all_tasks_blocked()
        await send(kernel, session["id"], "Then lint.", from_session=other["id"])
        before = await chat(kernel, session["id"])

    async with running(tmp_path, harness, FakePlace()) as kernel:
        connection = subscribed(kernel)
        await anyio.wait_all_tasks_blocked()
        replayed = changes(connection)
        after = await chat(kernel, session["id"])
        agent.play(Finishes(), Takes("Then lint."))
        await anyio.wait_all_tasks_blocked()
        taken = changes(connection)
        last = (await chat(kernel, session["id"]))["events"][-1]

    assert replayed == []
    assert after == before
    assert [e["sender"]["kind"] for e in after["events"]] == ["session", "agent"]
    assert texts(after["waiting"]) == ["Then lint."]
    assert [(c["event"]["text"], c["replaces"]) for c in taken] == [
        ("Then lint.", before["waiting"][0]["id"])
    ]
    assert last["sender"] == {"kind": "session", "session": other["id"]}


async def test_tools_and_notices_read_the_same_after_a_restart(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Run it."), Calls("bash", "{}", "c1", usage("r1")), Returns("c1", "ok"))
        await anyio.wait_all_tasks_blocked()
        await kernel.call("kernel.sessions.stop", {"id": session["id"]})
        agent.play(Interrupted(), Takes("Go on."), Returns("c9", "late"))
        await anyio.wait_all_tasks_blocked()
        before = await chat(kernel, session["id"])

    async with running(tmp_path, harness, FakePlace()) as kernel:
        connection = subscribed(kernel)
        await anyio.wait_all_tasks_blocked()
        after = await chat(kernel, session["id"])

    assert after == before
    assert changes(connection) == []
    shown = [(e["kind"], e["text"], e["result"]) for e in after["events"]]
    assert shown == [
        ("message", "Run it.", None),
        ("tool", "{}", "ok"),
        ("notice", "The turn was stopped.", None),
        ("message", "Go on.", None),
        ("tool", "", "late"),
    ]


async def test_an_ended_conversation_is_read_after_a_restart_without_its_harness(
    tmp_path: Path,
) -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        session, other = await create(kernel), await create(kernel)
        agent = harness.session(session["id"])
        await send(kernel, session["id"], "Run it.", from_session=other["id"])
        agent.play(Takes("Run it."), Calls("bash", "{}", "c1", usage("r1")), Returns("c1", "ok"))
        await anyio.wait_all_tasks_blocked()
        await kernel.call("kernel.sessions.stop", {"id": session["id"]})
        await kernel.call("kernel.sessions.end", {"id": session["id"]})
        before = await chat(kernel, session["id"])

    async with running(tmp_path, FakeHarness("other"), FakePlace()) as kernel:
        ended = await kernel.call("kernel.sessions.get", {"id": session["id"]})
        after = await chat(kernel, session["id"])
        older = await chat(kernel, session["id"], limit=2, before=after["events"][-1]["id"])

    assert ended["state"] == "ended"
    assert after == before
    shown = [(e["kind"], e["sender"]["kind"], e["result"]) for e in after["events"]]
    assert shown == [
        ("message", "session", None),
        ("tool", "agent", "ok"),
        ("notice", "kernel", None),
    ]
    assert older["events"] == after["events"][:2]


async def test_removing_a_session_removes_what_is_kept_of_its_conversation(
    tmp_path: Path,
) -> None:
    harness = FakeHarness(answer=lambda _: [Finishes()])
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = await create(kernel)
        await send(kernel, session["id"], "Hi.")
        kept = list((tmp_path / "chats").iterdir())
        await kernel.call("kernel.sessions.end", {"id": session["id"]})
        await kernel.call("kernel.sessions.remove", {"id": session["id"]})

    assert sorted(path.name for path in kept) == [f"{session['id']}.json", f"{session['id']}.jsonl"]
    assert list((tmp_path / "chats").iterdir()) == []


async def test_an_unreadable_conversation_is_logged_without_its_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Takes("Hi."))
        await anyio.wait_all_tasks_blocked()
    kept = tmp_path / "chats" / f"{session['id']}.json"
    kept.write_text(json.dumps({"waiting": [{"text": "s3cret"}]}))

    with caplog.at_level(logging.WARNING):
        async with running(tmp_path, harness, FakePlace()) as kernel:
            await anyio.wait_all_tasks_blocked()
            page = await chat(kernel, session["id"])

    assert texts(page["events"]) == ["Hi."]
    assert session["id"] in caplog.text
    assert "s3cret" not in caplog.text


async def test_a_conversation_opened_twice_at_once_is_one(tmp_path: Path) -> None:
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        opened: list[object] = []

        async def open_it() -> None:
            opened.append(await kernel.sessions.chats.open("s1"))

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(open_it)
            tasks.start_soon(open_it)

    assert opened[0] is opened[1]


class StuckPlace(FakePlace):
    """A fake place that, while `stuck`, cannot end a terminal."""

    stuck = False

    async def end(self, name: str) -> None:
        if self.stuck:
            raise PlaceUnreachableError("the machine is stopped")
        await super().end(name)


async def test_ending_an_agent_in_a_terminal_leaves_its_waiting_messages_gone_once(
    tmp_path: Path,
) -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), StuckPlace()
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel)
        id = {"id": session["id"]}
        harness.session(session["id"]).play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()
        sent = await send(kernel, session["id"], "Later.")
        connection = subscribed(kernel)
        place.stuck = True

        await refusal(kernel, "kernel.sessions.end", id)
        kept = await chat(kernel, session["id"])
        place.stuck = False
        await kernel.call("kernel.sessions.end", id)
        await kernel.call("kernel.sessions.end", id)
        await anyio.wait_all_tasks_blocked()
        ended = await chat(kernel, session["id"])

    async with running(tmp_path, FakeHarness("other"), FakePlace()) as kernel:
        again = await chat(kernel, session["id"])

    assert sent["delivery"] == "queued"
    assert texts(kept["waiting"]) == ["Later."]
    assert [(c["event"]["id"], c["gone"]) for c in changes(connection)] == [
        (sent["event"]["id"], True)
    ]
    assert ended["waiting"] == again["waiting"] == []
    assert texts(again["events"]) == ["Start."]

"""Bounds on the durable queue and on finished agent-message history."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel import chat_records, messages
from qoqpit.kernel.api.table import REFUSED, RpcError
from qoqpit.kernel.harnesses import Delivery
from qoqpit.kernel.input_confirmation import InputPosition, WaitingInput, file_boundary
from qoqpit.kernel.message_records import chat_event
from qoqpit.testing.fake_harness import Ends, FakeSession, Takes
from tests.chats import chat
from tests.messages import (
    answering,
    copies,
    key,
    listed,
    message,
    offered_when_stopped,
    place,
    reached,
    shown,
)
from tests.sessions import create, running

pytestmark = pytest.mark.anyio


async def test_a_full_queue_refuses_new_work_but_accepts_retries_and_other_recipients() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        sender = await create(kernel, place="local")
        worker = await create(kernel, place="local", name="Worker")
        other = await create(kernel, place="local")
        harness.session(worker["id"]).play(Takes("I am busy."))
        await anyio.wait_all_tasks_blocked()
        mine = key(local, sender["id"])
        for index in range(99):
            await kernel.call(
                "kernel.messages.send",
                {"key": mine, "to": worker["id"], "text": "Work.", "id": f"job-{index:04d}"},
            )

        retries = {"key": mine, "to": worker["id"], "text": "Work.", "id": "job-0000"}
        accepted: list[str] = []
        denied: list[RpcError] = []

        async def compete(id: str) -> None:
            try:
                sent = await kernel.call("kernel.messages.send", retries | {"id": id})
                accepted.append(sent["id"])
            except RpcError as error:
                denied.append(error)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(compete, "job-0099")
            tasks.start_soon(compete, "job-0100")
        again = await message(kernel, "send", **retries)
        await message(kernel, "send", **(retries | {"to": other["id"], "id": "other-job"}))
        queued = await listed(kernel, worker["id"])

    assert again["id"] == "job-0000"
    (admitted,) = accepted
    assert admitted in {"job-0099", "job-0100"}
    (refused,) = denied
    assert refused.code == REFUSED
    assert refused.data == {
        "reason": "the message queue for Worker is full (100)",
        "to": worker["id"],
    }
    assert len(queued) == 100
    assert {item["state"] for item in queued} == {"offered"}


async def test_the_next_message_change_expires_finished_history_but_keeps_the_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [datetime(2026, 8, 1, tzinfo=UTC)]
    monkeypatch.setattr(messages, "now", lambda: clock[0])
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        sender = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        mine, theirs = key(local, sender["id"]), key(local, worker["id"])
        await message(kernel, "send", key=mine, to=worker["id"], text="Settled.")
        (sent,) = await reached(kernel, worker["id"])
        await message(kernel, "read", key=theirs, id=sent["id"])
        clock[0] += timedelta(days=6)
        await message(kernel, "send", key=mine, to=worker["id"], text="Recent.")
        await reached(kernel, worker["id"])
        clock[0] += timedelta(days=2)
        await message(kernel, "send", key=mine, to=worker["id"], text="New.")
        history = await listed(kernel, worker["id"])

    async with running(tmp_path, harness, local) as kernel:
        history_after_restart = await listed(kernel, worker["id"])
        page = await chat(kernel, worker["id"])

    assert [item["text"] for item in history] == ["Recent.", "New."]
    assert [item["id"] for item in history_after_restart] == [item["id"] for item in history]
    original = next(event for event in page["events"] if event["text"].endswith("Settled."))
    assert original["sender"] == {"kind": "session", "session": sender["id"]}
    kept = json.loads((tmp_path / "chats" / f"{worker['id']}.json").read_text())
    assert sent["id"] not in json.dumps(kept["taken"])
    assert original["id"] not in kept["senders"]


def stored_messages(data: Path) -> list[dict[str, Any]]:
    stored: list[dict[str, Any]] = json.loads((data / "messages.json").read_text())["messages"]
    return stored


async def test_aged_pending_messages_outlive_one_session_but_orphans_are_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = datetime(2026, 8, 1, tzinfo=UTC)
    monkeypatch.setattr(messages, "now", lambda: old)
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        sender = await create(kernel, place="local")
        busy = await create(kernel, place="local")
        stopped = await create(kernel, place="local")
        harness.session(busy["id"]).play(Takes("Busy."))
        harness.session(stopped["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        mine = key(local, sender["id"])
        await message(kernel, "send", key=mine, to=busy["id"], text="Offered.")
        (offer,) = await reached(kernel, busy["id"], "offered")
        queued = await message(kernel, "send", key=mine, to=stopped["id"], text="Queued.")
        await kernel.call("kernel.sessions.end", {"id": sender["id"]})
        await kernel.call("kernel.sessions.remove", {"id": sender["id"]})

    monkeypatch.setattr(messages, "now", lambda: old + timedelta(days=8))
    async with running(tmp_path, harness, local) as kernel:
        fresh = await create(kernel, place="local")
        newcomer = await create(kernel, place="local")
        await message(
            kernel, "send", key=key(local, fresh["id"]), to=newcomer["id"], text="Trigger."
        )
        assert [
            (await listed(kernel, session))[0]["state"] for session in (busy["id"], stopped["id"])
        ] == [
            "offered",
            "queued",
        ]
        for id in (busy["id"], stopped["id"]):
            await kernel.call("kernel.sessions.end", {"id": id})
            await kernel.call("kernel.sessions.remove", {"id": id})
        await reached(kernel, newcomer["id"])
        await message(kernel, "send", key=key(local, fresh["id"]), to=newcomer["id"], text="Again.")

    assert {offer["id"], queued["id"]}.isdisjoint(item["id"] for item in stored_messages(tmp_path))


async def test_refused_messages_expire_from_refusal_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [datetime(2026, 8, 1, tzinfo=UTC)]
    monkeypatch.setattr(messages, "now", lambda: clock[0])
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        sender = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        other = await create(kernel, place="local")
        mine = key(local, sender["id"])
        harness.session(worker["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        await message(kernel, "send", key=mine, to=worker["id"], text="Held until the worker ends.")
        clock[0] += timedelta(days=8)
        await kernel.call("kernel.sessions.end", {"id": worker["id"]})
        await reached(kernel, worker["id"], "refused", offers=0)

        await message(kernel, "send", key=mine, to=other["id"], text="Later the same day.")
        (refused,) = await listed(kernel, worker["id"])
        clock[0] += timedelta(days=8)
        await message(kernel, "send", key=mine, to=other["id"], text="After the limit.")
        remaining = await listed(kernel, worker["id"])

    assert refused["state"] == "refused"
    assert remaining == []


async def test_a_change_drops_existing_orphaned_queue_records(tmp_path: Path) -> None:
    orphaned = [
        {
            "id": f"orphan-{state}",
            "sender": "removed-sender",
            "recipient": "removed-recipient",
            "text": "Stored work.",
            "state": state,
            "offers": offers,
            "sent": "2026-08-01T00:00:00Z",
        }
        for state, offers in (("queued", 0), ("offered", 1))
    ]
    (tmp_path / "messages.json").write_text(json.dumps({"messages": orphaned}))
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        sender = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        sent = await message(
            kernel, "send", key=key(local, sender["id"]), to=worker["id"], text="New work."
        )

    assert [item["id"] for item in stored_messages(tmp_path)] == [sent["id"]]


@pytest.mark.parametrize("source", ["without-identity", "same-file", "replaced-file", "earlier"])
async def test_a_copy_taken_after_expiration_keeps_its_sender(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    old = datetime(2026, 8, 1, tzinfo=UTC)
    monkeypatch.setattr(messages, "now", lambda: old)
    harness, local = answering(), place()
    original = b"Earlier line in the transcript\n"
    first_turn = b"First turn\n"

    async def with_real_boundary(agent: FakeSession, pending: WaitingInput) -> Delivery | None:
        if agent.transcript not in local.files:
            local.write_file(agent.transcript, original)
        boundary = await file_boundary(local, agent.transcript, 1)
        assert boundary is not None
        assert boundary.identity is not None
        if not await pending.begin_paste(boundary):
            return None
        delivery = await agent.send(pending.text)
        pending.state = "accepted"
        return delivery

    if source != "without-identity":
        monkeypatch.setattr(FakeSession, "try_input", with_real_boundary)
    worker = await offered_when_stopped(tmp_path, harness, local)
    agent = harness.session(worker)
    first_position = InputPosition(agent.transcript, len(original))
    async with running(tmp_path, harness, local) as kernel:
        await reached(kernel, worker, "offered", offers=2)
        if source != "without-identity":
            local.append_file(agent.transcript, first_turn)
        agent.play(Takes(agent.queue[0], first_position))
        (first,) = await reached(kernel, worker, offers=2)
        clock = old + timedelta(days=8)
        monkeypatch.setattr(messages, "now", lambda: clock)
        await message(kernel, "send", key=key(local, first["sender"]), to=worker, text="New work.")
        history = await listed(kernel, worker)
        match source:
            case "replaced-file":
                local.replace_file(agent.transcript, original + b"Another transcript\n")
            case "same-file" | "earlier":
                local.append_file(agent.transcript, b"Another turn\n")
        position = InputPosition(
            agent.transcript, 0 if source == "earlier" else len(original) + len(first_turn)
        )
        agent.play(Takes(agent.queue[0], position))
        page = await shown(kernel, worker, 2)

    sender = {"kind": "session", "session": first["sender"]}
    matches = source in {"without-identity", "same-file"}
    assert [item["text"] for item in history] == ["New work."]
    assert [event["sender"] for event in copies(page)] == [
        sender,
        sender if matches else {"kind": "person", "session": None},
    ]
    kept, _ = chat_records.load(tmp_path, worker)
    assert kept is not None
    assert [event.id for event in kept.expected] == ([] if matches else [chat_event(first["id"])])

"""Messages between agents across kernel restarts: kept, delivered once, and settled
when a restart came between two steps of a delivery."""

import json
import logging
import stat
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.chat_records import CHATS_FOLDER
from qoqpit.kernel.harnesses import ConversationEvent, Delivery, HarnessError
from qoqpit.kernel.message_records import KEY_FILE, MESSAGES_FILE
from qoqpit.testing.fake_harness import Ends, Finishes, Takes
from tests.chats import chat
from tests.messages import (
    answering,
    copies,
    following,
    gone,
    identity,
    key,
    listed,
    message,
    offered_when_stopped,
    place,
    reached,
    shown,
    taken,
    watching,
)
from tests.sessions import create, received, running

pytestmark = pytest.mark.anyio


def edit(path: Path, change: Any) -> None:
    """Change a kept file as a kernel stopped at another moment would have left it."""
    content = json.loads(path.read_text())
    change(content)
    path.write_text(json.dumps(content))


async def test_a_message_queued_before_a_restart_is_delivered_after_it(tmp_path: Path) -> None:
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        harness.session(worker["id"]).play(Takes("Work."), Ends())
        await anyio.wait_all_tasks_blocked()
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        (before,) = await listed(kernel, worker["id"])

    async with running(tmp_path, harness, local) as kernel:
        (kept,) = await listed(kernel, worker["id"])
        await kernel.call("kernel.sessions.resume", {"id": worker["id"]})
        (after,) = await reached(kernel, worker["id"])
        page = await chat(kernel, worker["id"])

    assert before["state"] == kept["state"] == "queued"
    assert (after["state"], after["offers"]) == ("delivered", 1)
    assert taken(page) == ["Work.", "Hi."]
    assert len(harness.session(worker["id"]).received) == 1


async def test_a_message_offered_before_a_restart_is_not_offered_again_and_is_delivered_once(
    tmp_path: Path,
) -> None:
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        agent = harness.session(worker["id"])
        agent.play(Takes("Work."))
        await anyio.wait_all_tasks_blocked()
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        await reached(kernel, worker["id"], "offered")

    async with running(tmp_path, harness, local) as kernel:
        (kept,) = await listed(kernel, worker["id"])
        agent.play(Finishes())
        (after,) = await reached(kernel, worker["id"])
        page = await chat(kernel, worker["id"])

    assert kept["state"] == "offered"
    assert (after["state"], after["offers"]) == ("delivered", 1)
    assert taken(page) == ["Work.", "Hi."]
    assert len(agent.received) == 1


async def test_a_restart_before_the_harness_took_it_gives_it_again_with_its_id(
    tmp_path: Path,
) -> None:
    """The kernel stopped after the conversation kept the message as waiting and before
    the harness's `send` took it; the harness says it does not hold it, so the earlier
    offer leaves the conversation, as a page that follows it is told, and the message is
    given again, as the same message with the same id."""
    harness, local = answering(), place()
    worker = await offered_when_stopped(tmp_path, harness, local)
    agent = harness.session(worker)
    (first,) = agent.received
    agent.queue.clear()
    agent.received.clear()

    async with running(tmp_path, harness, local) as kernel:
        (again,) = await reached(kernel, worker, "offered", 2)
        page = following(kernel)
        waiting = (await chat(kernel, worker))["waiting"]
        agent.play(Finishes())
        (after,) = await reached(kernel, worker, offers=2)
        shown = await chat(kernel, worker)
    async with running(tmp_path, harness, local) as kernel:
        kept = await chat(kernel, worker)

    assert again["delivered"] is None
    assert [w["id"] for w in waiting] == [f"message-{after['id']}.2"]
    assert gone(page) == [f"message-{after['id']}"]
    assert after["state"] == "delivered"
    assert agent.received == [first]
    assert taken(shown) == taken(kept) == ["Work.", "Hi."]
    assert shown["waiting"] == kept["waiting"] == []


async def cannot_read_transcript() -> list[ConversationEvent]:
    raise HarnessError("its records cannot be read")


@pytest.mark.parametrize("silence", ["unknown", "failing"])
async def test_a_restart_with_no_word_from_the_harness_before_it_took_it_gives_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, silence: str
) -> None:
    """The same stop, with a harness that cannot tell what it holds, or fails to: the
    message is given again, and the agent, which never had it, takes it once. Once taken,
    the message waits no more, as an open page is told and a page opened later shows."""
    harness, local = answering(), place()
    worker = await offered_when_stopped(tmp_path, harness, local)
    agent = harness.session(worker)
    agent.queue.clear()
    agent.received.clear()
    if silence == "failing":
        monkeypatch.setattr(agent, "input_history", cannot_read_transcript)

    async with running(tmp_path, harness, local) as kernel:
        await reached(kernel, worker, "offered", 2)
        page = following(kernel)
        agent.play(Finishes())
        (after,) = await reached(kernel, worker, offers=2)
        seen = await chat(kernel, worker)
    async with running(tmp_path, harness, local) as kernel:
        opened = await chat(kernel, worker)

    assert after["state"] == "delivered"
    assert len(agent.received) == 1
    assert taken(seen) == taken(opened) == ["Work.", "Hi."]
    assert gone(page) == [f"message-{after['id']}"]
    assert seen["waiting"] == opened["waiting"] == []


async def test_a_restart_with_no_word_from_the_harness_after_it_took_it_shows_it_twice_by_id(
    tmp_path: Path,
) -> None:
    """The same stop after the harness took the message, with a harness that cannot tell:
    it is given again, since a message shown twice is told by its id and a lost one is
    not. The agent sees both copies, with the same id and sender; the kernel keeps one
    message, offered twice."""
    harness, local = answering(), place()
    worker = await offered_when_stopped(tmp_path, harness, local)
    agent = harness.session(worker)

    async with running(tmp_path, harness, local) as kernel:
        await reached(kernel, worker, "offered", 2)
        agent.play(Finishes())
        (after,) = await reached(kernel, worker, offers=2)
        page = await shown(kernel, worker, 2)
        everything = await listed(kernel, worker)

    assert [m["id"] for m in everything] == [after["id"]]
    assert after["state"] == "delivered"
    assert len(agent.received) == 2
    assert [c["text"].split(" ")[1] for c in copies(page)] == [after["id"]] * 2
    assert [c["sender"] for c in copies(page)] == [
        {"kind": "session", "session": after["sender"]}
    ] * 2
    assert not any(c["uncertain"] for c in copies(page))
    assert page["waiting"] == []


async def test_each_interrupted_handover_can_be_offered_with_the_same_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, local = answering(), place()
    worker = await offered_when_stopped(tmp_path, harness, local)
    agent = harness.session(worker)
    send = agent.send
    for offer in (2, 3):
        sent = anyio.Event()

        async def record(text: str, seen: anyio.Event = sent) -> Delivery:
            delivery = await send(text)
            seen.set()
            return delivery

        monkeypatch.setattr(agent, "send", record)
        async with running(tmp_path, harness, local) as kernel:
            (pending,) = await reached(kernel, worker, "offered", offer)
            with anyio.fail_after(5):
                await sent.wait()
            assert len(agent.received) == offer
            if offer == 3:
                agent.play(Finishes())
                page = await shown(kernel, worker, 3)
                (settled,) = await reached(kernel, worker, offers=3)
                assert settled["id"] == pending["id"]
                assert [copy["text"].split(" ")[1] for copy in copies(page)] == [pending["id"]] * 3


async def test_a_copy_the_agent_takes_after_the_message_was_delivered_is_still_from_its_sender(
    tmp_path: Path,
) -> None:
    """As above, with the agent taking the second copy only later, after another restart:
    once the first copy is taken, the message waits no more, and the second copy, when
    it comes, is still shown from the sending session."""
    harness, local = answering(), place()
    worker = await offered_when_stopped(tmp_path, harness, local)
    agent = harness.session(worker)

    async with running(tmp_path, harness, local) as kernel:
        await reached(kernel, worker, "offered", 2)
        page = following(kernel)
        agent.play(Takes(agent.queue[0]))
        (after,) = await reached(kernel, worker, offers=2)
        first = await shown(kernel, worker, 1)
    async with running(tmp_path, harness, local) as kernel:
        opened = await chat(kernel, worker)
        agent.play(Takes(agent.queue[0]))
        later = await shown(kernel, worker, 2)
        (kept,) = await listed(kernel, worker)

    sender = {"kind": "session", "session": after["sender"]}
    assert gone(page) == [f"message-{after['id']}"]
    assert first["waiting"] == opened["waiting"] == later["waiting"] == []
    assert len(copies(first)) == len(copies(opened)) == 1
    assert [c["sender"] for c in copies(later)] == [sender, sender]
    assert not any(c["uncertain"] for c in copies(later))
    assert (kept["state"], kept["offers"]) == ("delivered", 2)
    assert len(agent.received) == 2


async def test_a_restart_after_marking_offered_but_before_the_harness_had_it_offers_it_again(
    tmp_path: Path,
) -> None:
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        agent = harness.session(worker["id"])
        agent.play(Takes("Work."))
        await anyio.wait_all_tasks_blocked()
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        await reached(kernel, worker["id"], "offered")
    edit(tmp_path / CHATS_FOLDER / f"{worker['id']}.json", lambda kept: kept.update(waiting=[]))
    agent.queue.clear()
    agent.received.clear()

    async with running(tmp_path, harness, local) as kernel:
        (again,) = await reached(kernel, worker["id"], "offered", 2)
        agent.play(Finishes())
        (after,) = await reached(kernel, worker["id"], offers=2)
        page = await chat(kernel, worker["id"])

    assert again["delivered"] is None
    assert after["state"] == "delivered"
    assert taken(page) == ["Work.", "Hi."]
    assert len(agent.received) == 1


async def test_a_restart_after_the_agent_took_it_but_before_it_was_marked_delivered_settles_it(
    tmp_path: Path,
) -> None:
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        await reached(kernel, worker["id"])

    def unsaved(kept: dict[str, Any]) -> None:
        (entry,) = kept["messages"]
        entry.update(state="offered", delivered=None)

    edit(tmp_path / MESSAGES_FILE, unsaved)

    async with running(tmp_path, harness, local) as kernel:
        connection = watching(kernel)
        (after,) = await reached(kernel, worker["id"])
        page = await chat(kernel, worker["id"])

    assert (after["state"], after["offers"]) == ("delivered", 1)
    assert after["delivered"] is not None
    assert received(connection) == []
    assert taken(page) == ["Hi."]
    assert len(harness.session(worker["id"]).received) == 1


async def test_a_session_keeps_its_key_across_a_restart_and_gets_the_new_address(
    tmp_path: Path,
) -> None:
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        kernel.messages.address = "http://127.0.0.1:7801/api/v1"
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
    first = identity(local, planner["id"])

    async with running(tmp_path, harness, local) as kernel:
        kernel.messages.address = "http://127.0.0.1:7802/api/v1"
    async with running(tmp_path, harness, local) as kernel:
        then = identity(local, planner["id"])
        sent = await message(kernel, "send", key=first["key"], to=worker["id"], text="Hi.")

    assert first["api"] == "http://127.0.0.1:7801/api/v1"
    assert then == {**first, "api": None}
    assert sent["sender"] == planner["id"]
    assert stat.S_IMODE((tmp_path / KEY_FILE).stat().st_mode) == 0o600


async def test_a_key_is_in_no_record_result_event_or_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    harness, local = answering(), place()
    async with running(tmp_path, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        connection = watching(kernel)
        mine = key(local, planner["id"])
        results = [
            await message(kernel, "send", key=mine, to=worker["id"], text="Hi."),
            await reached(kernel, worker["id"]),
            await message(kernel, "peers", session=planner["id"]),
            await kernel.call("kernel.sessions.list"),
            await chat(kernel, worker["id"]),
        ]
        for params in ({"key": mine, "to": "nobody", "text": "Hi."}, {"key": mine, "to": 5}):
            try:
                await kernel.call("kernel.messages.send", params)
            except Exception as error:  # noqa: BLE001 - every refusal is looked at alike
                results.append(str(getattr(error, "data", error)))
        events = received(connection)

    kept = [path.read_text() for path in tmp_path.rglob("*") if path.is_file()]  # noqa: ASYNC240 - the kernel has stopped
    secret = (tmp_path / KEY_FILE).read_text()
    shown = [json.dumps(results), json.dumps(events), caplog.text]
    assert not any(mine in text for text in [*shown, *kept])
    assert not any(secret in text for text in shown)

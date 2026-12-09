"""Messages between agents when a write fails, as a full disk makes it, or the kernel
stops between the writes of a message and of its recipient's conversation."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel import chat_records, message_records
from qoqpit.kernel.api.table import INTERNAL_ERROR
from qoqpit.kernel.data import KeptFiles
from qoqpit.kernel.input_confirmation import InputPosition
from qoqpit.kernel.record_files import Remainder
from qoqpit.testing.fake_harness import Says, Takes
from tests.chats import chat, usage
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
    states,
    taken,
    watching,
)
from tests.sessions import create, refusal, running

pytestmark = pytest.mark.anyio

pytestmark = pytest.mark.anyio


def failing_once(monkeypatch: pytest.MonkeyPatch, when: Callable[[list[Any]], bool]) -> list[str]:
    """Make the first save of the messages for which `when` holds fail, as a full disk
    does; the failures, as they came."""
    save, failed = message_records.save, list[str]()

    def failing(
        data: Path, messages: dict[str, Any], remaining: Remainder, files: KeptFiles
    ) -> None:
        if not failed and when(list(messages.values())):
            failed.append("the disk is full")
            raise OSError(failed[-1])
        save(data, messages, remaining, files)

    monkeypatch.setattr(message_records, "save", failing)
    return failed


async def test_a_send_that_could_not_be_kept_is_no_message_and_is_sent_again_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, local = answering(), place()
    failed = failing_once(monkeypatch, bool)
    async with running(tmp_path, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        connection = watching(kernel)
        params = {
            "key": key(local, planner["id"]),
            "to": worker["id"],
            "text": "Hi.",
            "id": "hello-0001",
        }
        lost = await refusal(kernel, "kernel.messages.send", params)
        nothing = (await listed(kernel, worker["id"]), states(connection))
        again = await message(kernel, "send", **params)
        (after,) = await reached(kernel, worker["id"])
    async with running(tmp_path, harness, local) as kernel:
        (kept,) = await listed(kernel, worker["id"])
        page = await chat(kernel, worker["id"])

    assert failed == ["the disk is full"]
    assert lost.code == INTERNAL_ERROR
    assert nothing == ([], [])
    assert again["id"] == after["id"] == kept["id"] == "hello-0001"
    assert (kept["state"], kept["offers"]) == ("delivered", 1)
    assert states(connection) == [("Hi.", "queued"), ("Hi.", "offered"), ("Hi.", "delivered")]
    assert taken(page) == ["Hi."]
    assert len(harness.session(worker["id"]).received) == 1


@pytest.mark.parametrize("step", ["offered", "delivered"])
async def test_a_change_that_could_not_be_kept_is_made_again_after_a_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """Marking a message offered, before it is given, or delivered, once the idle agent
    took it, fails once, as a full disk does: the change is not published, and is made
    again after a wait, with nothing else happening, and the agent is given it once."""
    harness, local = answering(), place()
    failed = failing_once(monkeypatch, lambda messages: messages[-1].state == step)
    async with running(tmp_path, harness, local) as kernel:
        kernel.messages.retry = 0.05
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        connection = watching(kernel)
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        (after,) = await reached(kernel, worker["id"])
        page = await chat(kernel, worker["id"])
    async with running(tmp_path, harness, local) as kernel:
        (kept,) = await listed(kernel, worker["id"])

    assert failed == ["the disk is full"]
    assert states(connection) == [("Hi.", "queued"), ("Hi.", "offered"), ("Hi.", "delivered")]
    assert (after["state"], after["offers"]) == (kept["state"], kept["offers"]) == ("delivered", 1)
    assert taken(page) == ["Hi."]
    assert page["waiting"] == []
    assert len(harness.session(worker["id"]).received) == 1


def chat_failing(
    monkeypatch: pytest.MonkeyPatch, when: Callable[[Any], bool], times: int
) -> list[str]:
    """Make the first `times` saves of a conversation's kept part for which `when` holds
    fail, as a full disk does; the failures, as they came."""
    save, failed = chat_records.save, list[str]()

    def failing(data: Path, session: str, kept: Any, files: KeptFiles) -> None:
        if len(failed) < times and when(kept):
            failed.append("the disk is full")
            raise OSError(failed[-1])
        save(data, session, kept, files)

    monkeypatch.setattr(chat_records, "save", failing)
    return failed


async def test_a_message_whose_waiting_could_not_be_kept_is_given_again_after_a_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The message is marked offered, and keeping it as waiting in the conversation fails,
    before the harness is given it: after a wait it is queued and given again, once,
    with nothing else happening. It is marked delivered once the conversation keeps the
    agent's receipt, which can be before the conversation shows it: both are waited for."""
    harness, local = answering(), place()
    failed = chat_failing(monkeypatch, lambda kept: bool(kept.waiting), 1)
    async with running(tmp_path, harness, local) as kernel:
        kernel.messages.retry = 0.05
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        connection = watching(kernel)
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        (after,) = await reached(kernel, worker["id"], offers=2)
        page = await shown(kernel, worker["id"], 1)

    assert failed == ["the disk is full"]
    assert [state for _, state in states(connection)] == [
        "queued",
        "offered",
        "queued",
        "offered",
        "delivered",
    ]
    assert after["state"] == "delivered"
    assert taken(page) == ["Hi."]
    assert page["waiting"] == []
    assert len(harness.session(worker["id"]).received) == 1


async def test_a_restart_after_marking_delivered_but_before_its_other_offer_was_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent took one of two copies, the message was kept delivered, and the kernel
    stopped before the other copy was set aside: after the restart, no copy waits, the
    recipient marks it read, and a later copy is still from its sender."""
    harness, local = answering(), place()
    worker = await offered_when_stopped(tmp_path, harness, local)
    agent = harness.session(worker)
    first_position = InputPosition(agent.transcript, len(agent.history))
    agent.play(Says("The earlier turn is still settling.", usage("earlier")))
    with monkeypatch.context() as stopped:
        failed = chat_failing(
            stopped, lambda kept: any(row.id.endswith(".2") for row in kept.expected), 100
        )
        async with running(tmp_path, harness, local) as kernel:
            await reached(kernel, worker, "offered", 2)
            agent.play(Takes(agent.queue[0], first_position))
            (delivered,) = await reached(kernel, worker, offers=2)
            await shown(kernel, worker, 1)

    async with running(tmp_path, harness, local) as kernel:
        opened = await chat(kernel, worker)
        read = await message(kernel, "read", key=key(local, worker), id=delivered["id"])
        agent.play(Takes(agent.queue[0]))
        later = await shown(kernel, worker, 2)

    sender = {"kind": "session", "session": delivered["sender"]}
    assert failed
    assert opened["waiting"] == later["waiting"] == []
    assert read["state"] == "read"
    assert [c["sender"] for c in copies(later)] == [sender, sender]
    assert len(agent.received) == 2

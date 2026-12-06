"""Chat and Broker receipt when an abandoned terminal attempt could still arrive."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from threading import Event

import anyio
import pytest

from qoqpit.kernel import chat_records
from qoqpit.kernel.api.table import INPUT_UNCERTAIN, INTERNAL_ERROR, REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Delivery
from qoqpit.kernel.input_confirmation import (
    FileBoundary,
    InputConfirmation,
    InputPosition,
    WaitingInput,
    file_boundary,
)
from qoqpit.kernel.message_envelopes import envelope
from qoqpit.kernel.message_records import Message
from qoqpit.kernel.places import InputUncertainError
from qoqpit.kernel.session_records import now
from qoqpit.testing.fake_harness import FakeHarness, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import changes, subscribed
from tests.messages import key, listed, message, place
from tests.sessions import create, running
from tests.test_codex_local import call, chat

pytestmark = pytest.mark.anyio
TRANSCRIPT = "/fake/transcript.jsonl"
BODY = "The same words"
BEFORE = b"A record from before the paste\n"


async def test_a_failed_removal_write_preserves_the_message_and_blocks_pasting_during_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, local = FakeHarness(), place()
    queued: list[WaitingInput] = []

    async def hold(message: WaitingInput) -> Delivery:
        queued.append(message)
        return "queued"

    async with running(tmp_path, harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        connection = subscribed(kernel)
        monkeypatch.setattr(harness.session(id), "send_waiting", hold, raising=False)
        event = (await call(kernel, "kernel.sessions.send", id=id, text=BODY))["event"]
        writing, release = anyio.Event(), Event()

        def fail_write(_data: Path, session: str, kept: chat_records.Kept) -> None:
            assert session == id
            assert kept.waiting == []
            anyio.from_thread.run_sync(writing.set)
            assert release.wait(5)
            raise OSError("synthetic disk write failure")

        async def remove() -> None:
            with pytest.raises(RpcError) as failed:
                await call(kernel, "kernel.sessions.removeWaiting", id=id, event=event["id"])
            assert failed.value.code == INTERNAL_ERROR

        with monkeypatch.context() as patch:
            patch.setattr(chat_records, "save", fail_write)
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(remove)
                try:
                    with anyio.fail_after(5):
                        await writing.wait()
                    terminal_input = InputConfirmation()
                    assert terminal_input.mark(FileBoundary(TRANSCRIPT), BODY)
                    assert not await terminal_input.start_paste(queued[0])
                finally:
                    release.set()

        assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == [event]
        assert not any(change["gone"] for change in changes(connection))
        result = await call(kernel, "kernel.sessions.removeWaiting", id=id, event=event["id"])
        assert result["outcome"] == "removed"
        assert [change["event"]["id"] for change in changes(connection) if change["gone"]] == [
            event["id"]
        ]
        assert not await queued[0].begin_paste(FileBoundary(TRANSCRIPT))
        with pytest.raises(RpcError) as stale:
            await call(kernel, "kernel.sessions.removeWaiting", id=id, event=event["id"])
        assert stale.value.code == REFUSED


def lose_one_enter(
    local: FakePlace, seen: list[WaitingInput]
) -> Callable[[WaitingInput], Awaitable[Delivery]]:
    async def send_waiting(pending: WaitingInput) -> Delivery:
        boundary = await file_boundary(local, TRANSCRIPT, 1)
        assert boundary is not None
        assert await pending.begin_paste(boundary)
        seen.append(pending)
        if len(seen) == 1:
            await pending.unconfirmed()
            raise InputUncertainError("synthetic loss of the Enter acknowledgement")
        pending.state = "accepted"
        return "delivered"

    return send_waiting


async def abandon(kernel: Kernel, id: str, text: str, instruction: str | None = None) -> None:
    with pytest.raises(RpcError) as lost:
        await call(kernel, "kernel.sessions.send", id=id, text=text, instruction=instruction)
    assert lost.value.code == INPUT_UNCERTAIN
    [waiting] = (await call(kernel, "kernel.sessions.chat", id=id))["waiting"]
    assert waiting["uncertain"]
    removed = await call(kernel, "kernel.sessions.removeWaiting", id=id, event=waiting["id"])
    assert removed["outcome"] == "removed"


async def test_a_late_turn_keeps_its_original_body_without_the_hidden_instruction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, local = FakeHarness(), place()
    local.write_file(TRANSCRIPT, BEFORE)
    async with running(None, harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        agent = harness.session(id)
        monkeypatch.setattr(agent, "send_waiting", lose_one_enter(local, []), raising=False)
        await abandon(kernel, id, "First\r\nLast", "Keep this\r\nprivate")
        local.append_file(TRANSCRIPT, b"Matching record\n")
        agent.play(
            Takes("First\r\nLast\n\nKeep this\nprivate", InputPosition(TRANSCRIPT, len(BEFORE)))
        )
        assert await chat(kernel, id, 1, messages_only=True) == [("person", "First\r\nLast")]


async def test_two_matching_turns_in_a_replaced_file_cannot_confirm_input_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, local = FakeHarness(), place()
    local.write_file(TRANSCRIPT, BEFORE)
    seen: list[WaitingInput] = []
    async with running(tmp_path, harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        monkeypatch.setattr(
            harness.session(id), "send_waiting", lose_one_enter(local, seen), raising=False
        )
        await abandon(kernel, id, BODY)
        second = (await call(kernel, "kernel.sessions.send", id=id, text=BODY))["event"]
        assert second["uncertain"]

    original = await file_boundary(local, TRANSCRIPT, 1)
    local.replace_file(TRANSCRIPT, BEFORE + b"First match\nSecond match\n")
    replaced = await file_boundary(local, TRANSCRIPT, 1)
    assert original is not None
    assert replaced is not None
    assert original.identity != replaced.identity
    async with running(tmp_path, harness, local) as reopened:
        harness.session(id).play(
            Takes(BODY, InputPosition(TRANSCRIPT, len(BEFORE))),
            Takes(BODY, InputPosition(TRANSCRIPT, len(BEFORE) + len(b"First match\n"))),
        )
        assert await chat(reopened, id, 2, messages_only=True) == [("person", BODY)] * 2
        assert (await call(reopened, "kernel.sessions.chat", id=id))["waiting"] == [second]
        assert len((await reopened.sessions.chats.open(id)).kept.abandoned) == 1
        assert len(seen) == 2


@pytest.mark.parametrize("literal", [False, True], ids=["same-body", "whole-envelope"])
async def test_an_abandoned_turn_does_not_confirm_the_broker_offer(
    monkeypatch: pytest.MonkeyPatch, *, literal: bool
) -> None:
    harness, local = FakeHarness(), place()
    local.write_file(TRANSCRIPT, BEFORE)
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local", name="Planner")
        worker = await create(kernel, place="local", name="Worker")
        sender, id = planner["id"], worker["id"]
        queued = Message(
            id="test-message", sender=sender, recipient=id, text=BODY, state="queued", sent=now()
        )
        given = envelope(queued, kernel.sessions.record(sender), harness.name, can_reply=True)
        agent = harness.session(id)
        monkeypatch.setattr(agent, "send_waiting", lose_one_enter(local, []), raising=False)
        abandoned = given if literal else BODY
        await abandon(kernel, id, abandoned)
        await message(kernel, "send", key=key(local, sender), to=id, text=BODY, id=queued.id)
        assert agent.received == [given]
        local.append_file(TRANSCRIPT, b"First match\n")
        agent.play(Takes(abandoned, InputPosition(TRANSCRIPT, len(BEFORE))))
        assert await chat(kernel, id, 1, messages_only=True) == [("person", abandoned)]
        assert (await listed(kernel, id))[0]["state"] == "offered"
        local.append_file(TRANSCRIPT, b"Second match\n")
        agent.play(Takes(given, InputPosition(TRANSCRIPT, len(BEFORE) + len(b"First match\n"))))
        assert await chat(kernel, id, 2, messages_only=True) == [
            ("person", abandoned),
            ("session", given),
        ]
        assert (await listed(kernel, id))[0]["state"] == "delivered"

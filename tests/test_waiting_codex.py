"""Waiting messages and uncertain Codex input in a private tmux terminal."""

import json
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import INPUT_UNCERTAIN, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import PLACES, InputUncertainError
from qoqpit.kernel.tmux import TmuxAttachment
from tests.test_codex_local import FIND_TIMEOUT, Machine, call, chat, machine, state
from tests.test_codex_local import pytestmark as codex_marks
from tests.test_waiting_broker import codex_prompt

pytestmark = codex_marks
codex_machine = machine


async def test_waiting_messages_keep_their_order_across_a_kernel_restart(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = codex_machine
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(machine.work / "keys.hex"))
    first = Kernel(machine.data)
    async with first.running():
        session = await call(
            first,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id, terminal = session["id"], session["terminal"]
        await call(first, "kernel.sessions.send", id=id, text="Warm up")
        before = await chat(first, id, 2, messages_only=True)
        place = first.contributions.of(PLACES)["local"].implementation
        async with place.attach(terminal) as client:
            await client.send(b"\x10")
        assert (await state(first, id, "waiting"))["waitingFor"] == "permission"
        waiting = []
        for text in ("First waiting", "Second waiting"):
            sent = await call(first, "kernel.sessions.send", id=id, text=text)
            assert sent["delivery"] == "queued"
            waiting.append(sent["event"])

    restarted = Kernel(machine.data)
    async with restarted.running():
        assert (await state(restarted, id, "waiting"))["waitingFor"] == "permission"
        assert (await call(restarted, "kernel.sessions.chat", id=id))["waiting"] == waiting
        sent = await call(restarted, "kernel.sessions.send", id=id, text="After restart")
        assert sent["delivery"] == "queued"
        place = restarted.contributions.of(PLACES)["local"].implementation
        async with place.attach(terminal) as client:
            await client.send(b"y")
        expected = [*before, ("person", "First waiting"), ("agent", "Echo: First waiting")]
        assert (await chat(restarted, id, 4, messages_only=True))[:4] == expected
        expected += [
            ("person", "Second waiting"),
            ("agent", "Echo: Second waiting"),
            ("person", "After restart"),
            ("agent", "Echo: After restart"),
        ]
        assert await chat(restarted, id, 8, messages_only=True) == expected
        assert (await call(restarted, "kernel.sessions.chat", id=id))["waiting"] == []
        await call(restarted, "kernel.sessions.end", id=id)


async def test_an_old_waiting_record_keeps_its_time_and_does_not_take_a_new_turn(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = codex_machine
    keys = machine.work / "keys.hex"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(keys))
    first = Kernel(machine.data)
    async with first.running():
        session = await call(
            first,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id, terminal = session["id"], session["terminal"]
        await call(first, "kernel.sessions.send", id=id, text="Warmup")
        await chat(first, id, 2, messages_only=True)
        await terminal_key(first, terminal, b"\x10")
        await state(first, id, "waiting")
        old = (await call(first, "kernel.sessions.send", id=id, text="Same text"))["event"]

    path = machine.data / "chats" / f"{id}.json"
    stored = json.loads(path.read_text())
    stored.pop("inputPhase", None)
    path.write_text(json.dumps(stored))

    restarted = Kernel(machine.data)
    async with restarted.running():
        assert (await call(restarted, "kernel.sessions.chat", id=id))["waiting"] == []
        new = (await call(restarted, "kernel.sessions.send", id=id, text=old["text"]))["event"]
        assert new["id"] != old["id"]
        await terminal_key(restarted, terminal, b"y")
        await chat(restarted, id, 5, messages_only=True)
        page = await call(restarted, "kernel.sessions.chat", id=id)
        assert page["waiting"] == []
        retained = page["events"][2]
        assert retained["id"] == old["id"]
        assert retained["at"] == old["at"]
        assert retained["notDeliveredReason"]
        assert not retained["waiting"]
        assert [event["text"] for event in page["events"][2:] if event["kind"] == "message"] == [
            "Same text",
            "Same text",
            "Echo: Same text",
        ]
        paste = b"\x1b[200~Same text\x1b[201~".hex()
        assert keys.read_text().splitlines().count(paste) == 1
        before = await call(restarted, "kernel.sessions.chat", id=id, before=old["id"])
        assert [event["text"] for event in before["events"]] == ["Warmup", "Echo: Warmup"]
        removed = await call(restarted, "kernel.sessions.removeWaiting", id=id, event=old["id"])
        assert removed["outcome"] == "removed"
        page = await call(restarted, "kernel.sessions.chat", id=id)
        assert old["id"] not in {event["id"] for event in page["events"]}
        await call(restarted, "kernel.sessions.end", id=id)


async def test_typing_is_durable_before_the_first_key_and_is_not_replayed_after_a_restart(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = codex_machine
    text = "Draft interrupted after paste"
    paste = b"\x1b[200~" + text.encode() + b"\x1b[201~"
    keys = machine.work / "keys.hex"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(keys))
    first = Kernel(machine.data)
    async with first.running():
        session = await call(
            first,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id, terminal = session["id"], session["terminal"]
        await call(first, "kernel.sessions.send", id=id, text="Warmup")
        before = await chat(first, id, 2, messages_only=True)
        harness: Any = first.contributions.of(HARNESSES)["codex"].implementation
        live: Any = first.sessions.live[id].session
        live.timing = type(harness.timing)(paste=30)
        path = machine.data / "chats" / f"{id}.json"
        received, attempted = anyio.Event(), []
        send = TmuxAttachment.send

        async def watch(client: TmuxAttachment, data: bytes) -> None:
            if data == paste:
                kept = json.loads(path.read_text())
                [row] = kept["waiting"]
                attempted.append(row["id"])
                assert kept["inputPhase"][row["id"]]["size"] > 0
            await send(client, data)
            if data == paste:
                received.set()

        async def queue() -> None:
            await call(first, "kernel.sessions.send", id=id, text=text)

        with monkeypatch.context() as patch:
            patch.setattr(TmuxAttachment, "send", watch)
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(queue)
                with anyio.fail_after(10):
                    await received.wait()
                tasks.cancel_scope.cancel()

    restarted = Kernel(machine.data)
    async with restarted.running():
        [retained] = (await call(restarted, "kernel.sessions.chat", id=id))["waiting"]
        assert [retained["id"]] == attempted
        assert retained["uncertain"]
        sent = await call(restarted, "kernel.sessions.send", id=id, text="After clearing the draft")
        assert sent["delivery"] == "queued"
        await terminal_key(restarted, terminal, b"\x15")
        result = await call(restarted, "kernel.sessions.removeWaiting", id=id, event=retained["id"])
        assert result["outcome"] == "removed"
        actual = await chat(restarted, id, 4, messages_only=True)
        assert actual == [
            *before,
            ("person", "After clearing the draft"),
            ("agent", "Echo: After clearing the draft"),
        ]
        assert keys.read_text().splitlines().count(paste.hex()) == 1
        await call(restarted, "kernel.sessions.end", id=id)


async def test_a_confirmed_enter_cannot_be_removed_while_the_transcript_is_delayed(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Turn with a delayed record"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(codex_machine.work / "keys.hex"))
    monkeypatch.setenv("QOQPIT_FIXTURE_DEFERRED_TURN", text)
    kernel = Kernel(codex_machine.data)
    async with kernel.running():
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(codex_machine.work),
        )
        id, terminal = session["id"], session["terminal"]
        place = kernel.contributions.of(PLACES)["local"].implementation
        await codex_prompt(place, terminal)
        sent = await call(kernel, "kernel.sessions.send", id=id, text=text)
        assert sent["delivery"] == "delivered"
        waiting = await call(kernel, "kernel.sessions.chat", id=id)
        assert waiting["events"] == []
        assert waiting["waiting"] == [sent["event"]]
        refused = await call(
            kernel, "kernel.sessions.removeWaiting", id=id, event=sent["event"]["id"]
        )
        assert refused == {
            "outcome": "alreadyTaken",
            "reason": "The agent already has the message.",
        }
        assert (await call(kernel, "kernel.sessions.chat", id=id)) == waiting
        await terminal_key(kernel, terminal, b"\x06")
        assert await chat(kernel, id, 2, messages_only=True) == [
            ("person", text),
            ("agent", f"Echo: {text}"),
        ]
        await call(kernel, "kernel.sessions.end", id=id)


async def test_a_paste_the_agent_draws_late_is_submitted_once(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Drawn after the paste wait"
    keys = codex_machine.work / "keys.hex"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(keys))
    monkeypatch.setenv("QOQPIT_FIXTURE_LATE_PASTE", "0.6")
    kernel = Kernel(codex_machine.data)
    async with kernel.running():
        harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
        harness.timing = type(harness.timing)(
            check=0.1, find=FIND_TIMEOUT, paste=0.3, read_timeout=5
        )
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(codex_machine.work),
        )
        id = session["id"]
        place = kernel.contributions.of(PLACES)["local"].implementation
        await codex_prompt(place, session["terminal"])
        sent = await call(kernel, "kernel.sessions.send", id=id, text=text)
        assert await chat(kernel, id, 2, messages_only=True) == [
            ("person", text),
            ("agent", f"Echo: {text}"),
        ]
        page = await call(kernel, "kernel.sessions.chat", id=id)
        typed = keys.read_text().splitlines()
        await call(kernel, "kernel.sessions.end", id=id)

    assert sent["delivery"] == "delivered"
    assert page["waiting"] == []
    assert typed == [(b"\x1b[200~" + text.encode() + b"\x1b[201~").hex(), b"\n".hex()]


async def test_a_second_lost_enter_ack_requires_its_own_turn_before_the_queue_moves(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Two accepted Enters"
    keys = codex_machine.work / "keys.hex"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(keys))
    monkeypatch.setenv("QOQPIT_FIXTURE_DEFERRED_TURN", text)
    kernel = Kernel(codex_machine.data)
    async with kernel.running():
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(codex_machine.work),
        )
        id, terminal = session["id"], session["terminal"]
        await call(kernel, "kernel.sessions.send", id=id, text="Warmup")
        warmup = await chat(kernel, id, 2, messages_only=True)
        await state(kernel, id, "idle")
        first = await send_without_ack(kernel, session, text, monkeypatch, reached=True)
        removed = await call(kernel, "kernel.sessions.removeWaiting", id=id, event=first["id"])
        assert removed["outcome"] == "removed"
        second = await send_without_ack(kernel, session, text, monkeypatch, reached=True)

        pair = [("person", text), ("agent", f"Echo: {text}")]
        await terminal_key(kernel, terminal, b"\x06")
        assert await chat(kernel, id, 4, messages_only=True) == [*warmup, *pair]
        await state(kernel, id, "idle")
        third = await call(kernel, "kernel.sessions.send", id=id, text="After both turns")
        assert third["delivery"] == "queued"
        assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == [
            second,
            third["event"],
        ]

        await terminal_key(kernel, terminal, b"\x06")
        expected = [
            *warmup,
            *pair,
            *pair,
            ("person", "After both turns"),
            ("agent", "Echo: After both turns"),
        ]
        assert await chat(kernel, id, len(expected), messages_only=True) == expected
        assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == []
        paste = (b"\x1b[200~" + text.encode() + b"\x1b[201~").hex()
        assert keys.read_text().splitlines().count(paste) == 2
        await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize("first_reached", [True, False], ids=["late-first", "only-second"])
async def test_removing_an_unconfirmed_enter_preserves_late_turns_after_restart(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch, *, first_reached: bool
) -> None:
    machine = codex_machine
    text = "Same synthetic text\nSecond line"
    keys = machine.work / "keys.hex"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(keys))
    monkeypatch.setenv("QOQPIT_FIXTURE_DEFERRED_TURN", text)
    kernel = Kernel(machine.data)
    async with kernel.running():
        harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
        harness.timing = type(harness.timing)(check=0.1, find=FIND_TIMEOUT)
        created = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id, terminal = created["id"], created["terminal"]
        await call(kernel, "kernel.sessions.send", id=id, text="Warmup")
        await chat(kernel, id, 2, messages_only=True)
        await state(kernel, id, "idle")
        first = await send_without_ack(
            kernel, created, text.replace("\n", "\r\n"), monkeypatch, reached=first_reached
        )
        await terminal_key(kernel, terminal, b"\x15")
        removed = await call(kernel, "kernel.sessions.removeWaiting", id=id, event=first["id"])
        assert removed["outcome"] == "removed"
        second = (await call(kernel, "kernel.sessions.send", id=id, text=text))["event"]
        assert second["uncertain"]
        await call(kernel, "kernel.sessions.send", id=id, text="Following turn")
        assert (await chat(kernel, id, 4, messages_only=True))[-2:] == [
            ("person", "Following turn"),
            ("agent", "Echo: Following turn"),
        ]
        await terminal_key(kernel, terminal, b"\x06")
        assert (await chat(kernel, id, 6, messages_only=True))[-2:] == [
            ("person", text),
            ("agent", f"Echo: {text}"),
        ]
        assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == [second]

    reopened = Kernel(machine.data)
    async with reopened.running():
        await state(reopened, id, "idle")
        assert (await call(reopened, "kernel.sessions.chat", id=id))["waiting"] == [
            second | {"waitingReason": "Your message may still be in the agent's input box."}
        ]
        if first_reached:
            await terminal_key(reopened, terminal, b"\x06")
            assert (await chat(reopened, id, 8, messages_only=True))[-2:] == [
                ("person", text),
                ("agent", f"Echo: {text}"),
            ]
        else:
            removed = await call(
                reopened, "kernel.sessions.removeWaiting", id=id, event=second["id"]
            )
            assert removed["outcome"] == "removed"
        assert (await call(reopened, "kernel.sessions.chat", id=id))["waiting"] == []
        await resume_and_message(reopened, id, terminal, 8 if first_reached else 6)
        paste = (b"\x1b[200~" + text.encode() + b"\x1b[201~").hex()
        assert keys.read_text().splitlines().count(paste) == 2
        await call(reopened, "kernel.sessions.end", id=id)


async def resume_and_message(kernel: Kernel, id: str, terminal: str, count: int) -> None:
    await terminal_key(kernel, terminal, b"\x04")
    await state(kernel, id, "interrupted")
    await call(kernel, "kernel.sessions.resume", id=id)
    await call(kernel, "kernel.sessions.send", id=id, text="After resume")
    assert (await chat(kernel, id, count + 2, messages_only=True))[-2:] == [
        ("person", "After resume"),
        ("agent", "Echo: After resume"),
    ]


async def send_without_ack(
    kernel: Kernel,
    session: dict[str, Any],
    text: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    reached: bool,
) -> dict[str, Any]:
    id, terminal = session["id"], session["terminal"]
    with monkeypatch.context() as patch:
        lose_enter(patch, terminal, reached=reached)
        with pytest.raises(RpcError) as lost:
            await call(kernel, "kernel.sessions.send", id=id, text=text)
        assert lost.value.code == INPUT_UNCERTAIN
    result: dict[str, Any] = await call(kernel, "kernel.sessions.chat", id=id)
    [waiting] = result["waiting"]
    assert waiting["uncertain"]
    return dict(waiting)


def lose_enter(patch: pytest.MonkeyPatch, terminal: str, *, reached: bool) -> None:
    send = TmuxAttachment.send

    async def unconfirmed(client: TmuxAttachment, data: bytes) -> None:
        if data != b"\r" or client.target != f"={terminal}:":
            await send(client, data)
            return
        if reached:
            await send(client, data)
        raise InputUncertainError("synthetic loss of the Enter acknowledgement")

    patch.setattr(TmuxAttachment, "send", unconfirmed)


async def terminal_key(kernel: Kernel, terminal: str, data: bytes) -> None:
    place = kernel.contributions.of(PLACES)["local"].implementation
    async with place.attach(terminal) as client:
        await client.send(data)

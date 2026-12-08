"""Broker messages when the recipient restarts inside the same kernel."""

import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.places import (
    Attachment,
    CommandResult,
    InputUncertainError,
    TerminalInfo,
    TerminalSpec,
)
from qoqpit.kernel.tmux import TmuxAttachment
from tests.claude_stand_in import DRAFT_FIXTURE
from tests.codex_stand_in import PASTE
from tests.messages import listed, reached
from tests.test_codex_local import call, chat, state
from tests.test_waiting_broker import codex_prompt, screen_contains, start, wait_for_uncertainty
from tests.test_waiting_drafts import OCCUPIED, LostPaste, terminal_client, waiting_reason
from tests.test_waiting_removal import Machine, machine

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]


def sender_key(host: Machine, sender: str) -> str:
    launches = host.files / "plugin-data" / "local-place" / "launches"
    identity = launches / message_launch(sender) / "identity.json"
    key: str = json.loads(identity.read_text())["key"]
    return key


async def warmed_recipient(
    host: Machine, monkeypatch: pytest.MonkeyPatch, harness: str
) -> tuple[str, str, str]:
    (host.folder / DRAFT_FIXTURE).touch()
    start_in = host.place.start

    async def wide_terminal(spec: TerminalSpec) -> TerminalInfo:
        return await start_in(replace(spec, width=440, height=26))

    monkeypatch.setattr(host.place, "start", wide_terminal)
    session = await start(host, harness, "QA recipient")
    id, terminal = str(session["id"]), str(session["terminal"])
    if harness == "claude-code":
        with anyio.fail_after(5):
            await screen_contains(host.place, terminal, "Fixture status", expected=True)
    await call(host.kernel, "kernel.sessions.send", id=id, text="Warmup")
    await chat(host.kernel, id, 2, messages_only=True)
    idle = await state(host.kernel, id, "idle")
    return id, terminal, str(idle["conversation"])


async def later_is_waiting(host: Machine, recipient: str, text: str) -> None:
    with anyio.fail_after(5):
        while True:
            page = await call(host.kernel, "kernel.sessions.chat", id=recipient)
            if any(row["text"].endswith(text) and not row["uncertain"] for row in page["waiting"]):
                return
            await anyio.sleep(0.01)


@pytest.mark.parametrize(
    ("harness", "already_waiting"),
    [
        ("claude-code", False),
        ("codex", False),
        ("copilot", False),
        pytest.param("codex", True, id="codex-with-a-later-row-already-waiting"),
    ],
)
async def test_a_resumed_recipient_gets_the_unconfirmed_offer_before_the_later_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str, *, already_waiting: bool
) -> None:
    first, later = "qa-resume-broker-001", "qa-resume-broker-002"
    text, next_text = "An interrupted Broker turn", "A later Broker turn"
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        kernel = host.kernel
        sender = await start(host, "claude-code", "QA sender")
        id, terminal, conversation = await warmed_recipient(host, monkeypatch, harness)
        send, pastes, lost = TmuxAttachment.send, [], False

        async def lose_enter(client: TmuxAttachment, data: bytes) -> None:
            nonlocal lost
            if client.target == f"={terminal}:" and text.encode() in data:
                pastes.append(data)
            if client.target == f"={terminal}:" and data == b"\r" and pastes and not lost:
                lost = True
                raise InputUncertainError("the Enter control reply was lost")
            await send(client, data)

        key = sender_key(host, sender["id"])
        later_message = {"key": key, "to": id, "text": next_text, "id": later}
        with monkeypatch.context() as transport:
            transport.setattr(TmuxAttachment, "send", lose_enter)
            sent = await call(kernel, "kernel.messages.send", key=key, to=id, text=text, id=first)
            assert sent["id"] == first
            with anyio.fail_after(5):
                await wait_for_uncertainty(host, id, first)
                await screen_contains(host.place, terminal, text, expected=True)
            assert len(pastes) == 1
            assert lost
        if already_waiting:
            await call(kernel, "kernel.messages.send", **later_message)
            await later_is_waiting(host, id, next_text)
        await host.place.end(terminal)
        await state(kernel, id, "interrupted")
        assert all(item.name != terminal for item in await host.place.terminals())
        if not already_waiting:
            following = await call(kernel, "kernel.messages.send", **later_message)
            assert following["id"] == later
            assert (following["state"], following["offers"]) == ("queued", 0)
        before = await call(kernel, "kernel.sessions.chat", id=id)
        assert all(event["sender"]["kind"] != "session" for event in before["events"])
        offered = {row["id"]: row for row in await listed(kernel, id)}
        assert (offered[first]["state"], offered[first]["offers"]) == ("offered", 1)

        resumed = await call(kernel, "kernel.sessions.resume", id=id)
        assert resumed["conversation"] == conversation
        with anyio.move_on_after(5):
            await reached(kernel, id, offers=2)
            await reached(kernel, id, offers=1)
        page = await call(kernel, "kernel.sessions.chat", id=id)
        settled = {row["id"]: (row["state"], row["offers"]) for row in await listed(kernel, id)}
        turns = [
            (row["sender"]["session"], row["text"].splitlines()[-1])
            for row in page["events"]
            if row["sender"]["kind"] == "session"
        ]
        assert (settled, turns, page["waiting"]) == (
            {first: ("delivered", 2), later: ("delivered", 1)},
            [(sender["id"], text), (sender["id"], next_text)],
            [],
        )
        await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_a_transcript_confirmed_offer_is_not_sent_again_on_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str
) -> None:
    message_id, text = "qa-confirmed-broker-001", "A transcript-confirmed Broker turn"
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        kernel = host.kernel
        sender = await start(host, "claude-code", "QA sender")
        id, terminal, conversation = await warmed_recipient(host, monkeypatch, harness)
        sent = await call(
            kernel,
            "kernel.messages.send",
            key=sender_key(host, sender["id"]),
            to=id,
            text=text,
            id=message_id,
        )
        assert sent["id"] == message_id
        [confirmed] = await reached(kernel, id)
        assert confirmed["id"] == message_id
        history = await chat(kernel, id, 4, messages_only=True)
        await host.place.end(terminal)
        await state(kernel, id, "interrupted")

        resumed = await call(kernel, "kernel.sessions.resume", id=id)
        assert resumed["conversation"] == conversation
        await call(kernel, "kernel.sessions.send", id=id, text="After resume")
        assert await chat(kernel, id, 6, messages_only=True) == [
            *history,
            ("person", "After resume"),
            ("agent", "Echo: After resume"),
        ]
        [settled] = await listed(kernel, id)
        assert (settled["id"], settled["state"], settled["offers"]) == (message_id, "delivered", 1)
        await call(kernel, "kernel.sessions.end", id=id)


def append_codex_receipt(home: Path, conversation: str, paste: bytes) -> None:
    [rollout] = (home / ".codex" / "sessions").glob(f"*/*/*/rollout-*-{conversation}.jsonl")
    item = {
        "type": "UserMessage",
        "content": [
            {"type": "text", "text": paste.removeprefix(PASTE[0]).removesuffix(PASTE[1]).decode()}
        ],
    }
    entry = {
        "timestamp": datetime.now(UTC).isoformat(),
        "type": "event_msg",
        "payload": {"type": "item_completed", "item": item},
    }
    with rollout.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry) + "\n")


class UnavailableRollout:
    def __init__(self, host: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tried = anyio.Event()
        self.available = anyio.Event()
        run = host.place.run

        async def delay(
            command: Sequence[str], time_limit: float, folder: str | None = None
        ) -> CommandResult:
            if "--input-source" in command and not self.available.is_set():
                self.tried.set()
                return CommandResult(1, b"", b"rollout not found yet", timed_out=False)
            return await run(command, time_limit, folder)

        monkeypatch.setattr(host.place, "run", delay)


@pytest.mark.parametrize("recorded", [True, False], ids=["late-receipt", "occupied-composer"])
async def test_resume_waits_until_it_can_check_the_previous_rollout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, recorded: bool
) -> None:
    message_id, text = "qa-late-broker-001", "An offer with a late rollout"
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        kernel = host.kernel
        sender = await start(host, "claude-code", "QA sender")
        id, terminal, conversation = await warmed_recipient(host, monkeypatch, "codex")
        loss = LostPaste(monkeypatch, terminal, text)
        sent = await call(
            kernel,
            "kernel.messages.send",
            key=sender_key(host, sender["id"]),
            to=id,
            text=text,
            id=message_id,
        )
        assert sent["id"] == message_id
        with anyio.fail_after(5):
            await wait_for_uncertainty(host, id, message_id)
        [paste] = [keys for keys in loss.keys if text.encode() in keys]
        await terminal_client(host, terminal, b"\x15")
        await terminal_client(host, terminal, b"\x04")
        await state(kernel, id, "interrupted")
        [retained] = [item for item in await host.place.terminals() if item.name == terminal]
        assert not retained.alive
        if recorded:
            append_codex_receipt(host.folder, conversation, paste)

        rollout = UnavailableRollout(host, monkeypatch)
        resumed = await call(kernel, "kernel.sessions.resume", id=id)
        assert resumed["conversation"] == conversation
        terminal = resumed["terminal"]
        with anyio.fail_after(5):
            await rollout.tried.wait()
        [offered] = await listed(kernel, id)
        assert (offered["id"], offered["state"], offered["offers"]) == (message_id, "offered", 1)
        if not recorded:
            draft = b"My private draft"
            await codex_prompt(host.place, terminal)
            await terminal_client(host, terminal, PASTE[0] + draft + PASTE[1])
            with anyio.fail_after(5):
                await screen_contains(host.place, terminal, draft.decode(), expected=True)
        key_count = len(loss.keys)
        rollout.available.set()
        if not recorded:
            assert [item["id"] for item in await reached(kernel, id, "offered", 2)] == [message_id]
            await waiting_reason(host, id, OCCUPIED)
            assert len(loss.keys) == key_count
            await terminal_client(host, terminal, b"\x15")
        offers = 1 if recorded else 2
        [delivered] = await reached(kernel, id, offers=offers)
        assert delivered["id"] == message_id
        await assert_only_turn(host, id, sender["id"], text)
        assert loss.keys.count(paste) == offers
        await call(kernel, "kernel.sessions.end", id=id)


async def assert_only_turn(host: Machine, id: str, sender: str, text: str) -> None:
    """The conversation's one turn of another session's words, once shown: a message is
    delivered once the agent takes its Enter, and its turn shows once the agent's
    transcript records it."""
    with anyio.fail_after(5):
        while True:
            page = await call(host.kernel, "kernel.sessions.chat", id=id)
            turns = [row for row in page["events"] if row["sender"]["kind"] == "session"]
            if turns:
                break
            await anyio.sleep(0.01)
    [turn] = turns
    assert turn["sender"]["session"] == sender
    assert turn["text"].endswith(text)
    assert page["waiting"] == []


@pytest.mark.parametrize("already_open", [False, True], ids=["unreadable", "no-open-rollout"])
async def test_resumed_codex_waits_for_a_transcript_boundary_before_typing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, already_open: bool
) -> None:
    message_id, text = "qa-resume-boundary", "Deliver only with a known boundary"
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        kernel = host.kernel
        sender = await start(host, "claude-code", "QA sender")
        id, terminal, conversation = await warmed_recipient(host, monkeypatch, "codex")
        await call(kernel, "kernel.terminals.end", place="local", name=terminal)
        await state(kernel, id, "interrupted")
        assert (await call(kernel, "kernel.sessions.resume", id=id))["conversation"] == conversation
        await state(kernel, id, "idle")
        if already_open:
            await call(kernel, "kernel.sessions.send", id=id, text="Open the resumed rollout")
            await chat(kernel, id, 4, messages_only=True)
            await state(kernel, id, "idle")

        calls: list[list[str]] = []
        keys: list[bytes] = []
        declined, release = anyio.Event(), anyio.Event()
        run, send = host.place.run, TmuxAttachment.send

        async def watch(client: TmuxAttachment, data: bytes) -> None:
            if client.target == f"={terminal}:":
                keys.append(data)
            await send(client, data)

        async def source(
            command: Sequence[str], time_limit: float, folder: str | None = None
        ) -> CommandResult:
            reply = await run(command, time_limit, folder)
            if "--input-source" in command:
                calls.append(list(command[5:]))
                if not release.is_set():
                    if len(calls) >= 2:
                        declined.set()
                    if already_open:
                        return CommandResult(0, b"null\n", b"", timed_out=False)
                    return CommandResult(
                        1, b"", b"rollout temporarily unavailable", timed_out=False
                    )
            return reply

        with monkeypatch.context() as fault:
            fault.setattr(TmuxAttachment, "send", watch)
            fault.setattr(host.place, "run", source)
            await call(
                kernel,
                "kernel.messages.send",
                key=sender_key(host, sender["id"]),
                to=id,
                text=text,
                id=message_id,
            )
            with anyio.fail_after(5):
                await declined.wait()
            wanted = ["--input-source"] if already_open else ["--input-source", conversation]
            assert calls[:2] == [wanted, wanted]
            [offered] = await listed(kernel, id)
            assert (offered["id"], offered["state"], offered["offers"]) == (
                message_id,
                "offered",
                1,
            )
            before = await call(kernel, "kernel.sessions.chat", id=id)
            assert [row["uncertain"] for row in before["waiting"]] == [False]
            assert keys == []
            release.set()
            [delivered] = await reached(kernel, id)
            assert delivered["id"] == message_id
            await assert_only_turn(host, id, sender["id"], text)
            paste, enter = keys
            assert text.encode() in paste
            assert enter == b"\r"
        await call(kernel, "kernel.sessions.end", id=id)


async def test_an_agent_stopping_during_reconciliation_keeps_the_old_offer_for_its_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    message_id, text = "qa-stopped-during-resume", "Keep this offer for the next process"
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        kernel = host.kernel
        id, terminal, conversation = await warmed_recipient(host, monkeypatch, "codex")
        other = await start(host, "claude-code", "QA other session")
        key = sender_key(host, other["id"])
        loss = LostPaste(monkeypatch, terminal, text)
        await call(kernel, "kernel.messages.send", key=key, to=id, text=text, id=message_id)
        with anyio.fail_after(5):
            await wait_for_uncertainty(host, id, message_id)
        [paste] = loss.keys
        await call(kernel, "kernel.terminals.end", place="local", name=terminal)
        await state(kernel, id, "interrupted")

        reading, release = anyio.Event(), anyio.Event()
        run = host.place.run

        async def source(
            command: Sequence[str], time_limit: float, folder: str | None = None
        ) -> CommandResult:
            reply = await run(command, time_limit, folder)
            if list(command[5:]) == ["--input-source", conversation] and not reading.is_set():
                assert reply.exit_code == 0
                assert json.loads(reply.stdout) is not None
                reading.set()
                await release.wait()
            return reply

        with monkeypatch.context() as pause:
            pause.setattr(host.place, "run", source)
            resumed = await call(kernel, "kernel.sessions.resume", id=id)
            assert resumed["conversation"] == conversation
            with anyio.fail_after(5):
                await reading.wait()
            await call(kernel, "kernel.terminals.end", place="local", name=resumed["terminal"])
            await state(kernel, id, "interrupted")
            barrier = "qa-worker-after-read"
            await call(
                kernel,
                "kernel.messages.send",
                key=sender_key(host, id),
                to=other["id"],
                text="The Broker continued",
                id=barrier,
            )
            release.set()
            await reached(kernel, other["id"])
            before = {row["id"]: row for row in await listed(kernel, id)}
            assert before[barrier]["state"] == "delivered"
            assert (before[message_id]["state"], before[message_id]["offers"]) == ("offered", 1)
            assert loss.keys == [paste]

        second = await call(kernel, "kernel.sessions.resume", id=id)
        assert second["conversation"] == conversation
        records = {row["id"]: row for row in await reached(kernel, id, offers=2)}
        assert records[message_id]["state"] == "delivered"
        await assert_only_turn(host, id, other["id"], text)
        assert loss.keys == [paste, paste, b"\r"]
        await call(kernel, "kernel.sessions.end", id=id)
        await call(kernel, "kernel.sessions.end", id=other["id"])


async def test_a_deferred_enter_that_loses_its_reply_leaves_one_offer_for_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    message_id, text = "qa-deferred-enter", "One offer across the missed redraw"
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        kernel = host.kernel
        sender = await start(host, "claude-code", "QA sender")
        id, terminal, conversation = await warmed_recipient(host, monkeypatch, "codex")
        keys: list[bytes] = []
        repaint, read_twice, lost = (anyio.Event() for _ in range(3))
        send, attach, hidden = TmuxAttachment.send, host.place.attach, 0

        async def watch(client: TmuxAttachment, data: bytes) -> None:
            if client.target == f"={terminal}:":
                keys.append(data)
                if data == b"\r" and not lost.is_set():
                    lost.set()
                    raise InputUncertainError("the deferred Enter reply was lost")
            await send(client, data)

        with monkeypatch.context() as transport:

            @asynccontextmanager
            async def attach_with_missed_redraw(name: str) -> AsyncIterator[Attachment]:
                async with attach(name) as client:
                    read = client.read

                    async def missed_redraw() -> bytes:
                        nonlocal hidden
                        screen = await read()
                        if name == terminal and keys and not repaint.is_set():
                            if hidden < 2:
                                hidden += 1
                                if hidden == 2:
                                    read_twice.set()
                                return b""
                            await repaint.wait()
                        return screen

                    with transport.context() as view:
                        view.setattr(client, "read", missed_redraw)
                        yield client

            transport.setattr(TmuxAttachment, "send", watch)
            transport.setattr(host.place, "attach", attach_with_missed_redraw)
            await call(
                kernel,
                "kernel.messages.send",
                key=sender_key(host, sender["id"]),
                to=id,
                text=text,
                id=message_id,
            )
            with anyio.fail_after(5):
                await read_twice.wait()
                [paste] = keys
                assert text.encode() in paste
                repaint.set()
                await lost.wait()
                await wait_for_uncertainty(host, id, message_id)
            assert keys == [paste, b"\r"]
            await call(kernel, "kernel.terminals.end", place="local", name=terminal)
            await state(kernel, id, "interrupted")
            assert (await call(kernel, "kernel.sessions.resume", id=id))[
                "conversation"
            ] == conversation
            [delivered] = await reached(kernel, id, offers=2)
            assert delivered["id"] == message_id
            await assert_only_turn(host, id, sender["id"], text)
            assert keys == [paste, b"\r", paste, b"\r"]
        await call(kernel, "kernel.sessions.end", id=id)

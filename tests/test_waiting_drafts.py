"""A terminal draft stays under the terminal user's control after a restart."""

import base64
import json
import os
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel import chat_records
from qoqpit.kernel.api.table import INPUT_UNCERTAIN, RpcError
from qoqpit.kernel.input_confirmation import FileBoundary, WaitingInput
from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.places import InputUncertainError
from qoqpit.kernel.tmux import TmuxAttachment
from tests.claude_stand_in import DRAFT_FIXTURE, HOLD_FIRST_REDRAW
from tests.messages import reached
from tests.places import own_tmux
from tests.test_codex_local import call, chat, state
from tests.test_waiting_broker import screen_contains, start, wait_for_uncertainty
from tests.test_waiting_removal import Machine, configured_machine, programs

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]
MESSAGE = "qa-restart-held-draft-001"
OCCUPIED = "The agent's input box holds text."
INTERRUPTED = "Your message may still be in the agent's input box."
CLEAR = b"\x15"
CHANGED = "Edited by the terminal client"
EDIT = b"\x1b[200~" + CHANGED.encode() + b"\x1b[201~"
PROMPTS = {
    "claude-code": "Fixture status",
    "codex": "Ask Codex to do anything",
    "copilot": "Interactive",
}


async def waiting_reason(machine: Machine, recipient: str, reason: str) -> dict[str, Any]:
    with anyio.fail_after(5):
        while True:
            page = await call(machine.kernel, "kernel.sessions.chat", id=recipient)
            for row in page["waiting"]:
                if row.get("waitingReason") == reason:
                    return dict(row)
            await anyio.sleep(0.01)


async def terminal_client(machine: Machine, terminal: str, data: bytes) -> None:
    await call(
        machine.kernel,
        "kernel.terminals.send",
        place=machine.place.id,
        name=terminal,
        data=base64.b64encode(data).decode(),
    )


async def offer(machine: Machine, data: Path, recipient: str, text: str) -> str:
    sender = await call(
        machine.kernel,
        "kernel.sessions.create",
        harness="claude-code",
        place="local",
        name="QA sender",
        folder=str(Path.home()),
    )
    identity = (
        data
        / "plugin-data"
        / "local-place"
        / "launches"
        / message_launch(sender["id"])
        / "identity.json"
    )
    sent = await call(
        machine.kernel,
        "kernel.messages.send",
        key=json.loads(identity.read_text())["key"],
        to=recipient,
        text=text,
        id=MESSAGE,
    )
    assert sent["id"] == MESSAGE
    return str(sender["id"])


class LostPaste:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, terminal: str, text: str) -> None:
        self.keys: list[bytes] = []
        self.pasted = anyio.Event()
        send = TmuxAttachment.send

        async def watch(client: TmuxAttachment, key: bytes) -> None:
            await send(client, key)
            if client.target == f"={terminal}:":
                self.keys.append(key)
                if text.encode() in key and not self.pasted.is_set():
                    self.pasted.set()
                    raise InputUncertainError("synthetic loss of the paste acknowledgement")

        monkeypatch.setattr(TmuxAttachment, "send", watch)


@pytest.mark.parametrize("ssh", [False, True], ids=["local", "ssh"])
@pytest.mark.parametrize("harness", ["codex", "claude-code", "copilot"])
@pytest.mark.parametrize("broker", [True, False], ids=["broker", "person"])
async def test_restart_leaves_the_draft_to_the_terminal_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, ssh: bool, harness: str, broker: bool
) -> None:
    text = "Leave this drafted message\nA second line"
    with configured_machine(tmp_path, monkeypatch, ssh=ssh) as prepared:
        if ssh and broker:
            executable = tmp_path / "local-bin"
            executable.mkdir()
            programs(executable, Path.home())
            monkeypatch.setenv("PATH", f"{executable}{os.pathsep}{os.environ['PATH']}")
        (prepared.folder / DRAFT_FIXTURE).touch()
        with own_tmux(prepared.data) if ssh and broker else nullcontext():
            async with prepared.running() as before:
                session = await start(before, harness, "QA recipient")
                recipient, terminal = str(session["id"]), str(session["terminal"])
                async with before.place.attach(terminal) as client:
                    await client.resize(440, 26)
                if harness == "claude-code":
                    with anyio.fail_after(5):
                        await screen_contains(
                            before.place, terminal, "Fixture status", expected=True
                        )
                loss = LostPaste(monkeypatch, terminal, text)
                sender = (await offer(before, prepared.data, recipient, text)) if broker else None
                if sender is None:
                    try:
                        sent = await call(
                            before.kernel, "kernel.sessions.send", id=recipient, text=text
                        )
                    except RpcError as error:
                        if error.code != INPUT_UNCERTAIN:
                            raise
                    else:
                        assert sent["delivery"] == "queued"
                with anyio.fail_after(5):
                    await loss.pasted.wait()
                    await screen_contains(
                        before.place, terminal, text.splitlines()[0], expected=True
                    )
                    if sender is not None:
                        await wait_for_uncertainty(before, recipient, MESSAGE)
                        # The earlier paste itself would be sent after the restart.
                        await terminal_client(before, terminal, EDIT)
                        await screen_contains(before.place, terminal, CHANGED, expected=True)
            async with prepared.running() as after:
                if sender is None:
                    await exercise_person(after, recipient, terminal, loss)
                else:
                    await exercise_broker(after, recipient, terminal, sender, loss)


async def exercise_broker(
    machine: Machine, recipient: str, terminal: str, sender: str, loss: LostPaste
) -> None:
    paste, edit = loss.keys
    [offered] = await reached(machine.kernel, recipient, state="offered", offers=2)
    assert offered["id"] == MESSAGE
    held = await waiting_reason(machine, recipient, OCCUPIED)
    assert not held["uncertain"]
    assert loss.keys == [paste, edit]
    page = await call(machine.kernel, "kernel.sessions.chat", id=recipient)
    assert not [event for event in page["events"] if event["kind"] == "message"]

    new_draft = await type_after_the_boundary(machine, recipient, terminal, held["id"], MESSAGE)
    assert await waiting_reason(machine, recipient, OCCUPIED) == held
    assert loss.keys == [paste, edit, CLEAR, new_draft]
    data = machine.kernel.data
    assert data is not None
    kept, _ = chat_records.load(data, recipient)
    assert kept is not None
    assert kept.input_phase[held["id"]] == "held"
    assert held["id"] not in kept.checking
    [still_offered] = await reached(machine.kernel, recipient, state="offered", offers=2)
    assert still_offered["id"] == MESSAGE
    page = await call(machine.kernel, "kernel.sessions.chat", id=recipient)
    assert not [event for event in page["events"] if event["kind"] == "message"]

    await terminal_client(machine, terminal, CLEAR)
    [delivered] = await reached(machine.kernel, recipient, offers=2)
    assert delivered["id"] == MESSAGE
    await chat(machine.kernel, recipient, 2, messages_only=True)
    page = await call(machine.kernel, "kernel.sessions.chat", id=recipient)
    [turn] = [row for row in page["events"] if row["sender"]["kind"] == "session"]
    assert turn["sender"]["session"] == sender
    assert turn["text"] == held["text"]
    assert page["waiting"] == []
    assert loss.keys == [paste, edit, CLEAR, new_draft, CLEAR, paste, b"\r"]


async def type_after_the_boundary(
    machine: Machine, recipient: str, terminal: str, event: str, message_text: str
) -> bytes:
    recorded, resume = anyio.Event(), anyio.Event()
    original = WaitingInput.begin_paste
    data = machine.kernel.data
    assert data is not None

    async def pause(message: WaitingInput, boundary: FileBoundary | None) -> bool:
        begun = await original(message, boundary)
        if begun and message_text in message.text and not recorded.is_set():
            kept, _ = chat_records.load(data, recipient)
            assert kept is not None
            assert isinstance(kept.input_phase[event], FileBoundary)
            recorded.set()
            with anyio.fail_after(5):
                await resume.wait()
        return begun

    text = "Second draft after the saved boundary"
    edit = b"\x1b[200~" + text.encode() + b"\x1b[201~"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(WaitingInput, "begin_paste", pause)
        try:
            await terminal_client(machine, terminal, CLEAR)
            with anyio.fail_after(5):
                await recorded.wait()
                await terminal_client(machine, terminal, edit)
                await screen_contains(machine.place, terminal, text, expected=True)
        finally:
            resume.set()
    return edit


async def test_a_waiting_person_message_rechecks_the_composer_without_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        (prepared.folder / DRAFT_FIXTURE).touch()
        async with prepared.running() as machine:
            session = await start(machine, "claude-code", "QA recipient")
            recipient, terminal = str(session["id"]), str(session["terminal"])
            with anyio.fail_after(5):
                await screen_contains(machine.place, terminal, "Fixture status", expected=True)
                await terminal_client(machine, terminal, b"An unfinished draft")
                await screen_contains(machine.place, terminal, "An unfinished draft", expected=True)
            text = "Message in the Qoqpit queue"
            sent = await call(machine.kernel, "kernel.sessions.send", id=recipient, text=text)
            assert sent["delivery"] == "queued"
            row = await waiting_reason(machine, recipient, OCCUPIED)
            assert row["id"] == sent["event"]["id"]
            await type_after_the_boundary(machine, recipient, terminal, row["id"], text)
            assert await waiting_reason(machine, recipient, OCCUPIED) == row
            page = await call(machine.kernel, "kernel.sessions.chat", id=recipient)
            assert not [event for event in page["events"] if event["kind"] == "message"]
            await terminal_client(machine, terminal, CLEAR)
            assert await chat(machine.kernel, recipient, 2, messages_only=True) == [
                ("person", text),
                ("agent", f"Echo: {text}"),
            ]


async def test_claude_message_waits_for_the_composer_to_redraw_after_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = "First fixture message"
    second = "First line of the waiting message\nSecond line of the waiting message"
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        hold = prepared.folder / HOLD_FIRST_REDRAW
        hold.touch()
        async with prepared.running() as machine:
            session = await start(machine, "claude-code", "QA recipient")
            recipient, terminal = str(session["id"]), str(session["terminal"])
            await call(machine.kernel, "kernel.sessions.send", id=recipient, text=first)
            before = await chat(machine.kernel, recipient, 2, messages_only=True)
            await state(machine.kernel, recipient, "idle")
            with anyio.fail_after(5):
                await screen_contains(
                    machine.place, terminal, f"\u276f\u00a0{first}", expected=True
                )

            send = TmuxAttachment.send
            keys_sent: list[bytes] = []

            async def watch(client: TmuxAttachment, keys: bytes) -> None:
                if client.target == f"={terminal}:":
                    keys_sent.append(keys)
                await send(client, keys)

            monkeypatch.setattr(TmuxAttachment, "send", watch)
            sent = await call(machine.kernel, "kernel.sessions.send", id=recipient, text=second)
            assert sent["delivery"] == "queued"
            waiting = await waiting_reason(machine, recipient, OCCUPIED)
            assert waiting["id"] == sent["event"]["id"]
            assert waiting["text"] == second
            assert keys_sent == []

            hold.unlink()
            assert await chat(machine.kernel, recipient, 4, messages_only=True) == [
                *before,
                ("person", second),
                ("agent", f"Echo: {second}"),
            ]
            await state(machine.kernel, recipient, "idle")
            assert (await call(machine.kernel, "kernel.sessions.chat", id=recipient))[
                "waiting"
            ] == []
            assert keys_sent == [b"\x1b[200~" + second.encode() + b"\x1b[201~", b"\r"]


@pytest.mark.parametrize("harness", ["claude-code", "codex"])
async def test_chat_leaves_a_draft_changed_after_the_paste_in_the_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str
) -> None:
    text = "Send these words\nand this second line"
    edited = "The words now in the terminal draft"
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        (prepared.folder / DRAFT_FIXTURE).touch()
        async with prepared.running() as machine:
            session = await start(machine, harness, "QA recipient")
            recipient, terminal = str(session["id"]), str(session["terminal"])
            with anyio.fail_after(5):
                await screen_contains(machine.place, terminal, PROMPTS[harness], expected=True)
            await call(machine.kernel, "kernel.sessions.send", id=recipient, text="Warm up")
            before = await chat(machine.kernel, recipient, 2, messages_only=True)
            await state(machine.kernel, recipient, "idle")
            send = TmuxAttachment.send
            keys_sent: list[bytes] = []

            async def replace_paste(client: TmuxAttachment, keys: bytes) -> None:
                if client.target == f"={terminal}:":
                    keys_sent.append(keys)
                if keys != b"\x1b[200~" + text.encode() + b"\x1b[201~":
                    await send(client, keys)
                    return
                await send(client, b"\x1b[200~" + edited.encode() + b"\x1b[201~")
                with anyio.fail_after(5):
                    await screen_contains(machine.place, terminal, edited, expected=True)

            monkeypatch.setattr(TmuxAttachment, "send", replace_paste)
            with pytest.raises(RpcError) as unconfirmed:
                await call(machine.kernel, "kernel.sessions.send", id=recipient, text=text)
            assert unconfirmed.value.code == INPUT_UNCERTAIN
            page = await call(machine.kernel, "kernel.sessions.chat", id=recipient)
            [waiting] = page["waiting"]
            assert waiting["text"] == text
            assert waiting["uncertain"]
            assert keys_sent == [b"\x1b[200~" + text.encode() + b"\x1b[201~"]
            with anyio.fail_after(5):
                await screen_contains(machine.place, terminal, edited, expected=True)
            await terminal_client(machine, terminal, b"\r")
            # The box was sent with other words: the message no longer waits, shown as not
            # delivered where it was sent.
            assert await chat(machine.kernel, recipient, 5, messages_only=True) == [
                *before,
                ("person", text),
                ("person", edited),
                ("agent", f"Echo: {edited}"),
            ]
            page = await call(machine.kernel, "kernel.sessions.chat", id=recipient)
            assert page["waiting"] == []


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_long_multiline_chat_arrives_whole_at_78_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str
) -> None:
    text = "\n".join(
        f"{line:02d}: " + "Przykładowy tekst, dwa  odstępy. " * 2 + "." for line in range(34)
    )
    assert len(text) > 2000
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        (prepared.folder / DRAFT_FIXTURE).touch()
        async with prepared.running() as machine:
            session = await start(machine, harness, "QA recipient")
            recipient, terminal = str(session["id"]), str(session["terminal"])
            await call(
                machine.kernel,
                "kernel.terminals.resize",
                place=machine.place.id,
                name=terminal,
                width=78,
                height=44,
            )
            with anyio.fail_after(5):
                await screen_contains(machine.place, terminal, PROMPTS[harness], expected=True)
            await terminal_client(machine, terminal, CLEAR)
            await call(machine.kernel, "kernel.sessions.send", id=recipient, text="Warm up")
            before = await chat(machine.kernel, recipient, 2, messages_only=True)
            await state(machine.kernel, recipient, "idle")
            await call(machine.kernel, "kernel.sessions.send", id=recipient, text=text)
            assert await chat(machine.kernel, recipient, 4, messages_only=True) == [
                *before,
                ("person", text),
                ("agent", f"Echo: {text}"),
            ]
            assert (await call(machine.kernel, "kernel.sessions.chat", id=recipient))[
                "waiting"
            ] == []


async def exercise_person(machine: Machine, recipient: str, terminal: str, loss: LostPaste) -> None:
    [paste] = loss.keys
    row = await waiting_reason(machine, recipient, INTERRUPTED)
    assert row["uncertain"]
    result = await call(
        machine.kernel, "kernel.sessions.removeWaiting", id=recipient, event=row["id"]
    )
    assert result["outcome"] == "removed"
    with anyio.fail_after(5):
        await screen_contains(machine.place, terminal, row["text"].splitlines()[0], expected=True)
    next_text = "After clearing the person's draft"
    sent = await call(machine.kernel, "kernel.sessions.send", id=recipient, text=next_text)
    assert sent["delivery"] == "queued"
    held = await waiting_reason(machine, recipient, OCCUPIED)
    assert held["id"] == sent["event"]["id"]
    assert loss.keys == [paste]

    await terminal_client(machine, terminal, CLEAR)
    assert await chat(machine.kernel, recipient, 2, messages_only=True) == [
        ("person", next_text),
        ("agent", f"Echo: {next_text}"),
    ]
    assert (await call(machine.kernel, "kernel.sessions.chat", id=recipient))["waiting"] == []
    assert loss.keys[0:2] == [paste, CLEAR]
    assert len(loss.keys) == 4
    assert next_text.encode() in loss.keys[2]
    assert loss.keys[3] == b"\r"

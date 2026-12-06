"""The waiting queue lives across the kernel and agent lifetimes on both places."""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event
from typing import Any

import anyio
import pytest

from qoqpit.kernel import chat_records
from qoqpit.kernel.api.table import REFUSED, RpcError
from qoqpit.kernel.data import KeptFiles
from qoqpit.kernel.places import Attachment, PlaceUnreachableError
from tests.ssh_place import append_state
from tests.test_codex_local import call, chat, state
from tests.test_waiting_removal import Machine, configured_machine, pause, press

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]
OLDER = ("First waiting", "Second waiting")
LATER = "After reopening"


@pytest.mark.parametrize("ssh", [False, True], ids=["local", "loopback"])
@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
@pytest.mark.parametrize("stopped", [False, True], ids=["running-agent", "stopped-agent"])
async def test_two_waiting_messages_and_a_new_one_are_taken_once_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str, *, ssh: bool, stopped: bool
) -> None:
    with configured_machine(tmp_path, monkeypatch, ssh=ssh) as prepared:
        async with prepared.running() as before:
            session, history, waiting = await stage_two_messages(before, harness)
            id, terminal = session["id"], session["terminal"]
            if stopped:
                await before.place.end(terminal)
                await state(before.kernel, id, "interrupted")

        async with prepared.running() as after:
            kernel = after.kernel
            assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == waiting
            if stopped:
                await call(kernel, "kernel.sessions.resume", id=id)
            else:
                assert (await state(kernel, id, "waiting"))["waitingFor"] == "permission"
            later = await call(kernel, "kernel.sessions.send", id=id, text=LATER)
            if not stopped:
                assert later["delivery"] == "queued"
                await release_question(after, harness, id, terminal)
            expected = list(history)
            for text in (*OLDER, LATER):
                expected.extend([("person", text), ("agent", f"Echo: {text}")])
            assert await chat(kernel, id, len(expected), messages_only=True) == expected
            assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == []
            await call(kernel, "kernel.sessions.end", id=id)


async def stage_two_messages(
    host: Machine, harness: str
) -> tuple[dict[str, Any], list[tuple[str, str]], list[dict[str, Any]]]:
    kernel = host.kernel
    session = await call(
        kernel,
        "kernel.sessions.create",
        harness=harness,
        place=host.place.id,
        folder=str(host.folder),
    )
    id = session["id"]
    await call(kernel, "kernel.sessions.send", id=id, text="Warmup")
    await chat(kernel, id, 2, messages_only=True)
    await state(kernel, id, "idle")
    await pause(host, harness, session)
    assert (await state(kernel, id, "waiting"))["waitingFor"] == "permission"
    count = 3 if harness == "copilot" else 2
    history = await chat(kernel, id, count, messages_only=True)
    events = []
    for text in OLDER:
        sent = await call(kernel, "kernel.sessions.send", id=id, text=text)
        assert sent["delivery"] == "queued"
        events.append(sent["event"])
    return session, history, events


async def release_question(host: Machine, harness: str, id: str, terminal: str) -> None:
    if harness == "codex":
        await press(host, terminal, b"y")
    elif harness == "claude-code":
        [hook] = host.files.rglob("state.jsonl")
        with hook.open("a") as log:
            append_state(log, "Stop", ["idle", None])
    else:
        await call(host.kernel, "kernel.sessions.stop", id=id)


async def test_copilot_refuses_a_terminal_command_before_it_can_join_the_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as before:
            session, history, waiting = await stage_two_messages(before, "copilot")
            id, terminal = session["id"], session["terminal"]
            with pytest.raises(RpcError) as rejected:
                await call(before.kernel, "kernel.sessions.send", id=id, text="/help")
            assert rejected.value.code == REFUSED
            assert "Use the Copilot terminal for commands." in rejected.value.data["reason"]
            assert (await call(before.kernel, "kernel.sessions.chat", id=id))["waiting"] == waiting
            await release_question(before, "copilot", id, terminal)
            for text in OLDER:
                history.extend([("person", text), ("agent", f"Echo: {text}")])
            assert await chat(before.kernel, id, len(history), messages_only=True) == history
            assert (await call(before.kernel, "kernel.sessions.chat", id=id))["waiting"] == []
            await call(before.kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize(
    ("harness", "queued"),
    [
        ("claude-code", True),
        ("codex", True),
        ("copilot", True),
        ("codex", False),
    ],
)
async def test_a_failed_first_key_record_holds_the_message_until_it_can_be_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str, *, queued: bool
) -> None:
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as before:
            session = await call(
                before.kernel,
                "kernel.sessions.create",
                harness=harness,
                place=before.place.id,
                folder=str(before.folder),
            )
            id = session["id"]
            await call(before.kernel, "kernel.sessions.send", id=id, text="Warmup")
            history = await chat(before.kernel, id, 2, messages_only=True)
            await state(before.kernel, id, "idle")
            release = None
            if queued:
                release = await pause(before, harness, session)
                await state(before.kernel, id, "waiting")
                if harness == "copilot":
                    history = await chat(before.kernel, id, 3, messages_only=True)
            text = "Save this before its first key"
            failed, writable = anyio.Event(), Event()
            save = chat_records.save

            def save_when_writable(
                data: Path, session_id: str, kept: chat_records.Kept, files: KeptFiles
            ) -> None:
                starting = any(
                    row.text == text and kept.boundary(row.id) is not None for row in kept.waiting
                )
                if session_id == id and starting and not writable.is_set():
                    anyio.from_thread.run_sync(failed.set)
                    raise OSError("the queue file is temporarily unwritable")
                save(data, session_id, kept, files)

            with monkeypatch.context() as patch:
                patch.setattr(chat_records, "save", save_when_writable)
                keys = watch_pastes(before, patch, text)
                sent = await call(before.kernel, "kernel.sessions.send", id=id, text=text)
                assert sent["delivery"] == "queued"
                if release is not None:
                    await release()
                with anyio.fail_after(5):
                    await failed.wait()
                on_disk = json.loads((prepared.data / "chats" / f"{id}.json").read_text())
                assert on_disk["inputPhase"][sent["event"]["id"]] == "held"
                assert keys == []
                writable.set()
                expected = [*history, ("person", text), ("agent", f"Echo: {text}")]
                assert await chat(before.kernel, id, len(expected), messages_only=True) == expected
                assert len(keys) == 1
            assert (await call(before.kernel, "kernel.sessions.chat", id=id))["waiting"] == []
            await call(before.kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_a_queued_paste_without_a_receipt_is_not_replayed_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str
) -> None:
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as before:
            session, history, waiting = await stage_two_messages(before, harness)
            id, terminal = session["id"], session["terminal"]
            text = waiting[0]["text"]
            reach = anyio.Event()

            def drop_after_paste() -> None:
                reach.set()
                raise PlaceUnreachableError("connection lost after writing a queued paste")

            with monkeypatch.context() as patch:
                pastes = watch_pastes(before, patch, text, drop_after_paste)
                await release_question(before, harness, id, terminal)
                with anyio.fail_after(5):
                    await reach.wait()
                    while True:
                        page = await call(before.kernel, "kernel.sessions.chat", id=id)
                        if page["waiting"][0]["uncertain"] and any(
                            event["kind"] == "notice" and "terminal" in event["text"]
                            for event in page["events"]
                        ):
                            break
                        await anyio.sleep(0.01)
                assert len(pastes) == 1
                assert page["waiting"][1] == waiting[1]

        async with prepared.running() as after:
            page = await call(after.kernel, "kernel.sessions.chat", id=id)
            assert page["waiting"][0] == {
                **waiting[0],
                "uncertain": True,
                "waitingReason": "Your message may still be in the agent's input box.",
            }
            assert page["waiting"][1] == waiting[1]
            assert await chat(after.kernel, id, len(history), messages_only=True) == history
            await press(after, terminal, b"\x15")
            removed = await call(
                after.kernel, "kernel.sessions.removeWaiting", id=id, event=waiting[0]["id"]
            )
            assert removed["outcome"] == "removed"
            later = waiting[1]["text"]
            expected = [*history, ("person", later), ("agent", f"Echo: {later}")]
            assert await chat(after.kernel, id, len(expected), messages_only=True) == expected
            assert not (await call(after.kernel, "kernel.sessions.chat", id=id))["waiting"]
            await call(after.kernel, "kernel.sessions.end", id=id)


def watch_pastes(
    host: Machine, patch: pytest.MonkeyPatch, text: str, after: Callable[[], None] | None = None
) -> list[bytes]:
    attach, pastes = host.place.attach, list[bytes]()

    @asynccontextmanager
    async def watch(name: str) -> AsyncIterator[Attachment]:
        async with attach(name) as terminal:
            send = terminal.send

            async def record(data: bytes) -> None:
                await send(data)
                if text.encode() in data:
                    pastes.append(data)
                    if after is not None:
                        after()

            with patch.context() as one:
                one.setattr(terminal, "send", record)
                yield terminal

    patch.setattr(host.place, "attach", watch)
    return pastes

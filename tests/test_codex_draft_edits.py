"""Concurrent terminal input through Qoqpit can invalidate a Codex draft."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest
from anyio import wait_all_tasks_blocked

from qoqpit.kernel.api.table import INPUT_UNCERTAIN, RpcError
from qoqpit.kernel.places import Attachment, InputUncertainError, TerminalNotFoundError
from qoqpit.kernel.terminal_typing import TerminalTyping
from qoqpit.kernel.terminal_wire import TERMINAL_NOT_FOUND
from qoqpit.kernel.tmux import TmuxAttachment
from tests.test_codex_local import call, chat, state
from tests.test_waiting_broker import screen_contains, start
from tests.test_waiting_drafts import CLEAR, terminal_client
from tests.test_waiting_removal import Machine, configured_machine

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]
ENTER = b"\r"
PROMPT = "Ask Codex to do anything"
LONG = ("a" * 2481, "b" * 2481, "[Pasted Content 2481 chars]")
WRAPPED = ("a" * 75 + "b", "a" * 75 + "\nb", "  b")


def paste(text: str) -> bytes:
    return b"\x1b[200~" + text.encode() + b"\x1b[201~"


async def ready(machine: Machine) -> tuple[str, str]:
    session = await start(machine, "codex", "Synthetic recipient")
    id, terminal = str(session["id"]), str(session["terminal"])
    await call(
        machine.kernel, "kernel.terminals.resize", place="local", name=terminal, width=78, height=26
    )
    with anyio.fail_after(5):
        await screen_contains(machine.place, terminal, PROMPT, expected=True)
    await terminal_client(machine, terminal, CLEAR)
    await call(machine.kernel, "kernel.sessions.send", id=id, text="Warm up")
    await chat(machine.kernel, id, 2, messages_only=True)
    await state(machine.kernel, id, "idle")
    return id, terminal


async def screen(machine: Machine, terminal: str, preview: str) -> bytes:
    with anyio.fail_after(5):
        await screen_contains(machine.place, terminal, preview, expected=True)
        async with machine.place.attach(terminal) as client:
            return await client.read()


async def replace_draft(machine: Machine, terminal: str, replacement: str, preview: str) -> bytes:
    await terminal_client(machine, terminal, CLEAR)
    await screen(machine, terminal, PROMPT)
    await terminal_client(machine, terminal, paste(replacement))
    return await screen(machine, terminal, preview)


async def page(machine: Machine, id: str) -> tuple[list[str], list[dict[str, Any]]]:
    result = await call(machine.kernel, "kernel.sessions.chat", id=id)
    turns = [
        event["text"]
        for event in result["events"]
        if event["kind"] == "message" and event["sender"]["kind"] == "person"
    ]
    return turns, result["waiting"]


async def assert_waiting(machine: Machine, id: str, event: str, text: str) -> list[str]:
    turns, [waiting] = await page(machine, id)
    assert (waiting["id"], waiting["text"], waiting["uncertain"]) == (event, text, True)
    return turns


@pytest.mark.parametrize(
    ("draft", "timing"),
    [(LONG, "before"), (WRAPPED, "before"), (LONG, "after"), (LONG, "other"), (WRAPPED, "other")],
    ids=["same-count", "hard-break", "after-final-check", "long-other-pane", "wrap-other-pane"],
)
async def test_edit_before_automatic_enter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, draft: tuple[str, str, str], timing: str
) -> None:
    text, replacement, preview = draft
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as machine:
            id, terminal = await ready(machine)
            other = None
            if timing == "other":
                session = await start(machine, "codex", "Second synthetic recipient")
                other = str(session["terminal"])
                await screen(machine, other, PROMPT)
            keys: list[bytes] = []
            composer, send = TerminalTyping.composer, TmuxAttachment.send

            async def record(client: TmuxAttachment, data: bytes) -> None:
                await send(client, data)
                if client.target == f"={terminal}:":
                    keys.append(data)

            @asynccontextmanager
            async def interleave(
                step: TerminalTyping, expected: str | None
            ) -> AsyncIterator[tuple[Attachment, str | None]]:
                if expected == text and timing == "before":
                    before = await screen(machine, terminal, preview)
                    assert before == await replace_draft(machine, terminal, replacement, preview)
                async with composer(step, expected) as reading:
                    if expected == text and timing == "after":
                        assert reading[1] == text
                        before = await screen(machine, terminal, preview)
                        assert before == await replace_draft(
                            machine, terminal, replacement, preview
                        )
                    if expected == text and other is not None:
                        draft = "Draft in another terminal"
                        await terminal_client(machine, other, paste(draft))
                        await screen(machine, other, draft)
                    yield reading

            monkeypatch.setattr(TerminalTyping, "composer", interleave)
            monkeypatch.setattr(TmuxAttachment, "send", record)
            if timing == "other":
                result = await call(machine.kernel, "kernel.sessions.send", id=id, text=text)
                assert result["delivery"] == "delivered"
                await chat(machine.kernel, id, 4, messages_only=True)
                assert await page(machine, id) == (["Warm up", text], [])
                assert keys == [paste(text), ENTER]
            else:
                with pytest.raises(RpcError) as error:
                    await call(machine.kernel, "kernel.sessions.send", id=id, text=text)
                assert error.value.code == INPUT_UNCERTAIN
                event = error.value.data["event"]
                assert await assert_waiting(machine, id, event, text) == ["Warm up"]
                assert keys == [paste(text), CLEAR, paste(replacement)]
                await screen(machine, terminal, preview)
                await terminal_client(machine, terminal, ENTER)
                await chat(machine.kernel, id, 4, messages_only=True)
                await state(machine.kernel, id, "idle")
                assert await assert_waiting(machine, id, event, text) == ["Warm up", replacement]
                assert keys == [paste(text), CLEAR, paste(replacement), ENTER]


async def test_terminal_input_waits_for_enter_already_in_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text, replacement, preview = LONG
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as machine:
            id, terminal = await ready(machine)
            entering, editing, release = anyio.Event(), anyio.Event(), anyio.Event()
            edit = paste(replacement)
            keys: list[bytes] = []
            send = TmuxAttachment.send

            async def pause_before_keys(client: TmuxAttachment, data: bytes) -> None:
                if client.target == f"={terminal}:" and data == ENTER:
                    entering.set()
                    await release.wait()
                if client.target == f"={terminal}:" and data == edit:
                    editing.set()
                await send(client, data)
                if client.target == f"={terminal}:":
                    keys.append(data)

            async def submit() -> None:
                result = await call(machine.kernel, "kernel.sessions.send", id=id, text=text)
                assert result["delivery"] == "delivered"

            monkeypatch.setattr(TmuxAttachment, "send", pause_before_keys)
            with anyio.fail_after(5):
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(submit)
                    await entering.wait()
                    tasks.start_soon(terminal_client, machine, terminal, edit)
                    await wait_all_tasks_blocked()
                    assert not editing.is_set()
                    assert keys == [paste(text)]
                    release.set()
            await chat(machine.kernel, id, 4, messages_only=True)
            assert await page(machine, id) == (["Warm up", text], [])
            assert keys == [paste(text), ENTER, paste(replacement)]
            await screen(machine, terminal, preview)


async def test_edit_before_deferred_enter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text, replacement, preview = LONG
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as machine:
            id, terminal = await ready(machine)
            composer, send = TerminalTyping.composer, TmuxAttachment.send
            release = anyio.Event()
            deferred = False
            keys: list[bytes] = []

            @asynccontextmanager
            async def delay(
                step: TerminalTyping, expected: str | None
            ) -> AsyncIterator[tuple[Attachment, str | None]]:
                nonlocal deferred
                if expected == text and deferred:
                    await release.wait()
                async with composer(step, expected) as (client, draft):
                    missing = expected == text and not deferred
                    if missing:
                        deferred = True
                    yield client, None if missing else draft

            async def record(client: TmuxAttachment, data: bytes) -> None:
                await send(client, data)
                if client.target == f"={terminal}:":
                    keys.append(data)

            monkeypatch.setattr(TerminalTyping, "composer", delay)
            monkeypatch.setattr(TmuxAttachment, "send", record)
            result = await call(machine.kernel, "kernel.sessions.send", id=id, text=text)
            assert result["delivery"] == "queued"
            before = await screen(machine, terminal, preview)
            assert before == await replace_draft(machine, terminal, replacement, preview)
            release.set()
            with anyio.fail_after(5):
                while True:
                    turns, [waiting] = await page(machine, id)
                    if waiting["uncertain"] or ENTER in keys:
                        break
                    await anyio.sleep(0.02)
            assert waiting["id"] == result["event"]["id"]
            assert waiting["uncertain"]
            assert waiting["text"] == text
            assert turns == ["Warm up"]
            assert keys == [paste(text), CLEAR, paste(replacement)]
            await screen(machine, terminal, preview)


@pytest.mark.parametrize("uncertain", [False, True], ids=["refused", "unconfirmed"])
async def test_only_possible_terminal_writes_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, uncertain: bool
) -> None:
    text, replacement, preview = LONG
    edit = paste(replacement)
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as machine:
            id, terminal = await ready(machine)
            composer, send = TerminalTyping.composer, TmuxAttachment.send
            keys: list[bytes] = []

            async def lose_receipt(client: TmuxAttachment, data: bytes) -> None:
                if data == edit and not uncertain:
                    raise TerminalNotFoundError("synthetic refusal before the first byte")
                await send(client, data)
                if client.target == f"={terminal}:":
                    keys.append(data)
                if data == edit:
                    raise InputUncertainError("synthetic missing acknowledgement")

            @asynccontextmanager
            async def interleave(
                step: TerminalTyping, expected: str | None
            ) -> AsyncIterator[tuple[Attachment, str | None]]:
                async with composer(step, expected) as reading:
                    if expected == text:
                        with pytest.raises(RpcError) as error:
                            await terminal_client(machine, terminal, edit)
                        assert error.value.code == (
                            INPUT_UNCERTAIN if uncertain else TERMINAL_NOT_FOUND
                        )
                    yield reading

            monkeypatch.setattr(TerminalTyping, "composer", interleave)
            monkeypatch.setattr(TmuxAttachment, "send", lose_receipt)
            if uncertain:
                with pytest.raises(RpcError) as error:
                    await call(machine.kernel, "kernel.sessions.send", id=id, text=text)
                assert error.value.code == INPUT_UNCERTAIN
                assert await assert_waiting(machine, id, error.value.data["event"], text) == [
                    "Warm up"
                ]
                assert keys == [paste(text), edit]
                await screen(machine, terminal, preview)
            else:
                result = await call(machine.kernel, "kernel.sessions.send", id=id, text=text)
                assert result["delivery"] == "delivered"
                await chat(machine.kernel, id, 4, messages_only=True)
                assert await page(machine, id) == (["Warm up", text], [])
                assert keys == [paste(text), ENTER]

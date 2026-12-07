"""A Broker offer interrupted between paste and Enter can be sent again."""

import json
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.places import InputUncertainError, Place
from qoqpit.kernel.tmux import TmuxAttachment
from tests.messages import reached
from tests.test_codex_local import call, chat, state
from tests.test_waiting_removal import Machine, configured_machine, press

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]


@pytest.mark.parametrize("lost_receipt", [False, True], ids=["restart-after-paste", "lost-receipt"])
async def test_an_interrupted_broker_offer_is_submitted_again_with_its_original_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, lost_receipt: bool
) -> None:
    message_id, text = "qa-restart-broker-001", "An interrupted Broker turn"
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as before:
            sender = await start(before, "claude-code", "QA broker sender")
            recipient = await start(before, "codex", "QA broker recipient")
            id, terminal = recipient["id"], recipient["terminal"]
            await call(before.kernel, "kernel.sessions.send", id=id, text="Warmup")
            history = await chat(before.kernel, id, 2, messages_only=True)
            await state(before.kernel, id, "idle")
            if not lost_receipt:
                harness: Any = before.kernel.contributions.of(HARNESSES)["codex"].implementation
                live: Any = before.kernel.sessions.live[id].session
                live.timing = type(harness.timing)(paste=30)
            receive, send = anyio.Event(), TmuxAttachment.send
            trace: list[bytes] = []

            async def seen(client: TmuxAttachment, data: bytes) -> None:
                await send(client, data)
                if text.encode() in data:
                    trace.append(data)
                    receive.set()
                    if lost_receipt and len(trace) == 1:
                        raise InputUncertainError("the control reply to the paste was lost")

            ident = (
                prepared.data
                / "plugin-data"
                / "local-place"
                / "launches"
                / message_launch(sender["id"])
                / "identity.json"
            )
            monkeypatch.setattr(TmuxAttachment, "send", seen)
            sent = await call(
                before.kernel,
                "kernel.messages.send",
                key=json.loads(ident.read_text())["key"],
                to=id,
                text=text,
                id=message_id,
            )
            assert sent["id"] == message_id
            with anyio.fail_after(5):
                await receive.wait()
                await screen_contains(before.place, terminal, text, expected=True)
                if lost_receipt:
                    await wait_for_uncertainty(before, id, message_id)
            await press(before, terminal, b"\x15")
            with anyio.fail_after(5):
                await screen_contains(
                    before.place, terminal, "Ask Codex to do anything", expected=True
                )
                await screen_contains(before.place, terminal, text, expected=False)
            assert len(trace) == 1

        async with prepared.running() as after:
            [delivered] = await reached(after.kernel, id, offers=2)
            assert delivered["id"] == message_id
            assert len(trace) == 2
            assert trace[0] == trace[1]
            await chat(after.kernel, id, len(history) + 2, messages_only=True)
            page = await call(after.kernel, "kernel.sessions.chat", id=id)
            [attributed] = [row for row in page["events"] if row["sender"]["kind"] == "session"]
            assert attributed["sender"]["session"] == sender["id"]
            assert attributed["text"].endswith(text)
            assert page["waiting"] == []
            key_log = [
                bytes.fromhex(line) for line in (after.folder / "keys.hex").read_text().splitlines()
            ]
            assert key_log[-3:] == [b"\x15", trace[1], b"\n"]
            await call(after.kernel, "kernel.sessions.end", id=id)


async def start(machine: Machine, harness: str, name: str) -> dict[str, Any]:
    session: dict[str, Any] = await call(
        machine.kernel,
        "kernel.sessions.create",
        harness=harness,
        name=name,
        place=machine.place.id,
        folder=str(machine.folder),
    )
    return session


async def wait_for_uncertainty(machine: Machine, id: str, message: str) -> None:
    while True:
        page = await call(machine.kernel, "kernel.sessions.chat", id=id)
        if page["waiting"] and page["waiting"][0]["uncertain"]:
            break
        await anyio.sleep(0.01)
    [offered] = await reached(machine.kernel, id, state="offered")
    assert offered["id"] == message


async def screen_contains(place: Place, terminal: str, text: str, *, expected: bool) -> None:
    while True:
        async with place.attach(terminal) as client:
            screen = await client.read()
        if (text.encode() in screen) is expected:
            return
        await anyio.sleep(0.01)


async def codex_prompt(place: Place, terminal: str) -> None:
    with anyio.fail_after(5):
        await screen_contains(place, terminal, "Ask Codex to do anything", expected=True)

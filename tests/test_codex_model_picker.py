"""The chat receipt for interactive local input in the Codex terminal."""

import json
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from tests.sessions import newest_reply
from tests.test_codex_local import Machine, call, chat, machine, state
from tests.test_codex_local import pytestmark as codex_marks
from tests.test_waiting_codex import terminal_key

pytestmark = codex_marks
codex_machine = machine
PICKER_PASTE = b"\x1b[200~/model\x1b[201~"
SELECTED = "Model changed to fixture-model low for this session only"
CHOOSE = (
    "Choose a model in the terminal. Press S on the reasoning level to apply it "
    "to this session only, or Esc to go back."
)


async def test_chat_model_picker_selection_cancellation_and_next_message(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = codex_machine
    keys = machine.work / "model.keys"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(keys))
    monkeypatch.setenv("QOQPIT_FIXTURE_MODEL_PICKER", "1")
    config = machine.digest()
    kernel = Kernel(machine.data)
    async with kernel.running():
        created = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id, terminal = created["id"], created["terminal"]
        await call(kernel, "kernel.sessions.send", id=id, text="Before the picker")
        await chat(kernel, id, 2)
        await state(kernel, id, "idle")
        assert await newest_reply(kernel, id, ("model-sol", "low")) == ("model-sol", "low")

        for step, (keys_to_type, result) in enumerate(
            [
                (b"\rs", SELECTED),
                (b"\rs", SELECTED),
                (b"n\rs", "Model changed to fixture-alternate high for this session only"),
                (b"x", "Model selection cancelled."),
            ],
            1,
        ):
            queued = await call(kernel, "kernel.sessions.send", id=id, text="/model")
            command = queued["event"]["id"]
            assert (await state(kernel, id, "waiting"))["waitingFor"] == "question"
            assert (await command_row(kernel, id, command, "waiting", step))["result"] == CHOOSE
            await terminal_key(kernel, terminal, keys_to_type)
            assert (await command_row(kernel, id, command, "events", step))["result"] == result
            assert machine.digest() == config
        await call(kernel, "kernel.sessions.send", id=id, text="After the picker")
        actual = await chat(kernel, id, 8, messages_only=True)
        assert actual[-2:] == [("person", "After the picker"), ("agent", "Echo: After the picker")]
        chosen = ("fixture-alternate", "high")
        assert await newest_reply(kernel, id, chosen) == chosen
        observed = keys.read_text().splitlines()
        assert observed.count(PICKER_PASTE.hex()) == 4
        assert observed.count(b"\x1b[200~After the picker\x1b[201~".hex()) == 1
        await terminal_key(kernel, terminal, b"\x04")


async def test_a_legacy_submission_does_not_claim_an_unrelated_terminal_choice(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = codex_machine
    keys = machine.work / "model.keys"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(keys))
    monkeypatch.setenv("QOQPIT_FIXTURE_MODEL_PICKER", "1")
    kernel = Kernel(machine.data)
    async with kernel.running():
        created = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id, terminal = created["id"], created["terminal"]
        await call(kernel, "kernel.sessions.send", id=id, text="Before restart")
        await chat(kernel, id, 2)
        await state(kernel, id, "idle")
        sent = await call(kernel, "kernel.sessions.send", id=id, text="/model")
        old = sent["event"]["id"]
        await command_row(kernel, id, old, "waiting")

    # Older builds kept a delivery boundary but no owned picker state.
    path = machine.data / "chats" / f"{id}.json"
    kept = json.loads(path.read_text())
    kept["waiting"][0]["result"] = None
    path.write_text(json.dumps(kept))
    reopened = Kernel(machine.data)
    async with reopened.running():
        await state(reopened, id, "waiting")
        await terminal_key(reopened, terminal, b"x")
        await state(reopened, id, "idle")
        await terminal_key(reopened, terminal, PICKER_PASTE)
        await terminal_key(reopened, terminal, b"\r\rs")
        with anyio.fail_after(10):
            while not any(  # noqa: ASYNC110 - poll the stand-in's transcript on disk
                "thread_settings_applied" in p.read_text()
                for p in (machine.home / ".codex").rglob("rollout-*.jsonl")
            ):
                await anyio.sleep(0.1)
        timeline = await call(reopened, "kernel.sessions.chat", id=id)
        [retained] = timeline["waiting"]
        assert (retained["id"], retained["result"], retained["uncertain"]) == (old, None, True)
        assert not any(event["text"] == "/model" for event in timeline["events"])
        assert keys.read_text().splitlines().count(PICKER_PASTE.hex()) == 2
        removed = await call(reopened, "kernel.sessions.removeWaiting", id=id, event=old)
        assert removed["outcome"] == "removed"
        await call(reopened, "kernel.sessions.send", id=id, text="After clearing the old entry")
        assert (await chat(reopened, id, 4))[-1] == ("agent", "Echo: After clearing the old entry")
        await terminal_key(reopened, terminal, b"\x04")


async def command_row(
    kernel: Kernel, id: str, event: str, group: str, step: int | None = None
) -> dict[str, Any]:
    """The command's row in `group` once it has a result; on a timeout, the picker step and
    where the command's row last was, without the rest of the chat."""
    last: tuple[str, dict[str, Any]] | None = None
    try:
        with anyio.fail_after(10):
            while True:
                result = await call(kernel, "kernel.sessions.chat", id=id)
                for name in ("waiting", "events"):
                    for row in result.get(name, ()):
                        if row["id"] == event:
                            last = name, dict(row)
                            if name == group and row["result"] is not None:
                                return dict(row)
                await anyio.sleep(0.1)
    except TimeoutError as error:
        raise TimeoutError(f"picker step {step}: no result in {group}; last row {last}") from error

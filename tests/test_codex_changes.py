"""A running Codex session's model and reasoning level, changed through the public API in the
stand-in's `/model` picker for that session only: at once while it is idle, once it is idle
while it works, withdrawn, and refused where the picker offers no choice for this session."""

from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.testing.start_choices import holds
from tests.sessions import newest_reply, stored_command
from tests.test_codex_local import Machine, call, chat, machine, state
from tests.test_codex_local import pytestmark as codex_marks

pytestmark = codex_marks
codex_machine = machine
REFUSED = "does not exist or you do not have access to it."


async def created(kernel: Kernel, machine: Machine) -> str:
    folder = str(machine.work)
    made = await call(
        kernel, "kernel.sessions.create", harness="codex", place="local", folder=folder
    )
    id: str = made["id"]
    await call(kernel, "kernel.sessions.send", id=id, text="Hello")
    await chat(kernel, id, 2)
    await state(kernel, id, "idle")
    await newest_reply(kernel, id, ("model-sol", "low"))
    return id


async def change(kernel: Kernel, id: str, kind: str, value: str) -> dict[str, Any]:
    answer: dict[str, Any] = await call(
        kernel, "kernel.sessions.change", id=id, kind=kind, value=value
    )
    return answer


async def settled(kernel: Kernel, id: str) -> dict[str, Any]:
    with anyio.fail_after(30):
        while (options := await call(kernel, "kernel.sessions.changes", id=id))["waiting"]:  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.1)
    return dict(options)


def confirmations(machine: Machine) -> list[str]:
    files = sorted((machine.home / ".codex" / "sessions").rglob("rollout-*.jsonl"))
    lines = files[0].read_text().splitlines() if files else []
    return [line for line in lines if "thread_settings_applied" in line]


async def test_an_idle_codex_changes_its_level_and_model_for_this_session_only(
    codex_machine: Machine,
) -> None:
    machine = codex_machine
    config = machine.digest()
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        options = await call(kernel, "kernel.sessions.changes", id=id)
        high = await change(kernel, id, "effort", "high")
        most = await change(kernel, id, "effort", "max")
        luna = await change(kernel, id, "model", "model-luna")
        shown = await call(kernel, "kernel.sessions.get", id=id)
        await call(kernel, "kernel.sessions.send", id=id, text="After")
        after = await chat(kernel, id, 4, messages_only=True)
        assert machine.digest() == config

    assert options["kinds"] == ["model", "effort", "compaction"]
    assert [m["efforts"] for m in options["models"]] == [
        ["low", "medium", "high", "xhigh", "max", "ultra"],
        ["low", "medium", "high"],
    ]
    outcomes = [(answer["outcome"], answer["reason"]) for answer in (high, most, luna)]
    assert outcomes == [("applied", None)] * 3
    assert (shown["model"], shown["effort"]) == ("model-luna", "high")
    assert len(confirmations(machine)) == 3
    assert after[-2:] == [("person", "After"), ("agent", f"The model `model-luna` {REFUSED}")]


async def test_a_change_waits_while_codex_works_and_a_withdrawn_one_is_never_made(
    codex_machine: Machine,
) -> None:
    machine = codex_machine
    config = machine.digest()
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        await call(kernel, "kernel.sessions.send", id=id, text="work on it")
        await state(kernel, id, "working")
        withdrawn = await change(kernel, id, "model", "model-luna")
        await call(kernel, "kernel.sessions.withdrawChange", id=id, kind="model")
        waiting = await change(kernel, id, "effort", "medium")
        await anyio.sleep(1)
        before = len(confirmations(machine))
        await call(kernel, "kernel.sessions.stop", id=id)
        done = await settled(kernel, id)
        shown = await call(kernel, "kernel.sessions.get", id=id)
        assert machine.digest() == config

    assert (withdrawn["outcome"], waiting["outcome"]) == ("waiting", "waiting")
    assert before == 0
    assert (done["last"]["kind"], done["last"]["outcome"]) == ("effort", "applied")
    assert (shown["model"], shown["effort"]) == (None, "medium")
    assert len(confirmations(machine)) == 1


async def test_without_a_choice_for_this_session_codex_is_left_unchanged(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = codex_machine
    monkeypatch.setenv("QOQPIT_FIXTURE_NO_SESSION_KEY", "1")
    config = machine.digest()
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        refused = await change(kernel, id, "effort", "high")
        shown = await call(kernel, "kernel.sessions.get", id=id)
        await call(kernel, "kernel.sessions.send", id=id, text="After")
        after = await chat(kernel, id, 4, messages_only=True)
        assert machine.digest() == config

    assert refused["outcome"] == "failed"
    assert refused["reason"] == "Codex's picker did not offer this session only."
    assert shown["effort"] == "low"
    assert confirmations(machine) == []
    assert after[-2:] == [("person", "After"), ("agent", "Echo: After")]


async def test_codex_starts_with_an_effort_and_a_permission_mode_for_this_session_only(
    codex_machine: Machine,
) -> None:
    """The auto-compact limit nobody names is Codex's default for a new session, 350k."""
    machine = codex_machine
    config = machine.digest()
    kernel = Kernel(machine.data)
    async with kernel.running():
        made = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
            effort="xhigh",
            permissionMode="never-ask",
        )
        await call(kernel, "kernel.sessions.send", id=made["id"], text="Hello")
        await chat(kernel, made["id"], 2)
        replied = await newest_reply(kernel, made["id"], ("model-sol", "xhigh"))
        command = stored_command(machine.data, made["id"])
        assert machine.digest() == config

    assert (made["effort"], made["permissionMode"], made["compact"]) == (
        "xhigh",
        "never-ask",
        "350k",
    )
    assert replied == ("model-sol", "xhigh")
    assert holds(command, ["-c", 'model_reasoning_effort="xhigh"'])
    assert holds(command, ["--sandbox", "workspace-write", "--ask-for-approval", "never"])
    assert holds(command, ["-c", "model_auto_compact_token_limit=350000"])


async def test_a_codex_session_that_names_no_mode_starts_in_full_access(
    codex_machine: Machine,
) -> None:
    machine = codex_machine
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        made = await call(kernel, "kernel.sessions.get", id=id)
        command = stored_command(machine.data, id)

    assert made["permissionMode"] == "full-access"
    assert holds(command, ["--sandbox", "danger-full-access", "--ask-for-approval", "never"])
    assert "--dangerously-bypass-approvals-and-sandbox" not in command

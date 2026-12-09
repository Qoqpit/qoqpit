"""A running Claude Code session's model, effort and auto-compact window, changed through the
public API in the stand-in: the model and the effort for that session only in its `/model`
picker with `s`, the window with `/autocompact`, which Claude Code keeps for the model, once
the agent is idle, withdrawn, and failed where the picker offers no choice for this session;
and the plugin's look at the screen, which takes no picker of its own change for a question."""

import json
import re
from collections.abc import AsyncIterator
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Change, ChangeOutcome, ChangingSession, LaunchRequest
from qoqpit.kernel.places import Place
from qoqpit.kernel.terminal_keys import ENTER, ESCAPE, TerminalKeys
from qoqpit.testing.harnesses import take, until
from qoqpit.testing.start_choices import holds
from tests.claude_code import PLUGIN, claude_code
from tests.claude_stand_in import HOLD_PICKER
from tests.places import kernel_place
from tests.sessions import newest_reply, stored_command
from tests.test_claude_code_local import Machine, machine, started
from tests.test_claude_code_local import pytestmark as claude_marks
from tests.test_codex_local import call, chat, state

pytestmark = claude_marks
claude_machine = machine
SAID = re.compile(r"<local-command-stdout>(.*?)</local-command-stdout>")


@pytest.fixture
async def claude_place(claude_machine: Machine) -> AsyncIterator[Place]:
    async with kernel_place(claude_machine.data) as local:
        yield local


async def created(kernel: Kernel, machine: Machine, **start: object) -> str:
    """A session that has answered once, started with `start`: `use_defaults=False` leaves
    its window to Claude Code, which a new session otherwise starts at 400k."""
    folder = str(machine.work)
    where = {"harness": "claude-code", "place": "local", "folder": folder}
    chosen = {"permissionMode": "manual"} | start
    made = await call(kernel, "kernel.sessions.create", **where, **chosen)
    id: str = made["id"]
    await call(kernel, "kernel.sessions.send", id=id, text="Hello")
    await chat(kernel, id, 2)
    await state(kernel, id, "idle")
    await newest_reply(kernel, id, ("claude-stand-in", "high"))
    return id


async def change(kernel: Kernel, id: str, kind: str, value: str) -> dict[str, Any]:
    answer: dict[str, Any] = await call(
        kernel, "kernel.sessions.change", id=id, kind=kind, value=value
    )
    return answer


async def made(kernel: Kernel, id: str, kind: str, value: str) -> dict[str, Any]:
    """How a change given right after another ended, once it is made.

    Why: the change before opened Claude Code's `/model` picker, and the session's look at
    its screen, once a second, may still take the picker for a question and show the
    session waiting until its next look; a change given meanwhile waits for the idle prompt
    and is made there."""
    answer = await change(kernel, id, kind, value)
    if answer["outcome"] != "waiting":
        return answer
    with anyio.fail_after(30):
        while (done := await call(kernel, "kernel.sessions.changes", id=id))["waiting"]:  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.1)
    assert done["last"]["kind"] == kind
    return {"outcome": done["last"]["outcome"], "reason": done["last"]["reason"]}


def said(machine: Machine) -> list[str]:
    files = sorted((machine.home / ".claude" / "projects").rglob("*.jsonl"))
    return SAID.findall(files[0].read_text()) if files else []


def kept(machine: Machine) -> tuple[str, str]:
    return machine.digest(), (machine.home / ".claude.json").read_text()


async def test_an_idle_claude_code_changes_its_effort_model_and_window_for_this_session_only(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    settings = json.loads(machine.settings.read_text())
    before = kept(machine)
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        options = await call(kernel, "kernel.sessions.changes", id=id)
        low = await change(kernel, id, "effort", "low")
        sonnet = await made(kernel, id, "model", "claude-sonnet-5-5[1m]")
        shown = await call(kernel, "kernel.sessions.get", id=id)
        assert kept(machine) == before
        window = await made(kernel, id, "compact", "400k")
        await call(kernel, "kernel.sessions.send", id=id, text="After")
        after = await chat(kernel, id, 4, messages_only=True)
        replied = await newest_reply(kernel, id, ("claude-sonnet-5-5", "low"))
        events = (await call(kernel, "kernel.sessions.chat", id=id))["events"]

    assert options["kinds"] == ["model", "effort", "compact", "compaction"]
    assert options["compactKept"] is True
    outcomes = [(answer["outcome"], answer["reason"]) for answer in (low, sonnet, window)]
    assert outcomes == [("applied", None)] * 3
    assert (shown["model"], shown["effort"]) == ("claude-sonnet-5-5[1m]", "low")
    assert said(machine) == [
        "Set model to `Opus 5.5 (default)` for this session only with `low` effort",
        "Set model to `Sonnet 5.5` for this session only",
        "Auto-compact window for Sonnet 5.5 set to 400k tokens",
    ]
    windows = {"modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 400000}}}
    assert json.loads(machine.settings.read_text()) == settings | windows
    assert [event["text"] for event in events if event["kind"] == "notice"][-1] == (
        "Auto-compact set to 400k. Claude Code keeps this size for Sonnet 5.5 on this computer "
        "and account, past this session."
    )
    assert after[-2:] == [("person", "After"), ("agent", "Echo: After")]
    assert replied == ("claude-sonnet-5-5", "low")


async def test_a_change_waits_while_claude_code_works_and_a_withdrawn_one_is_never_made(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    before = kept(machine)
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        await call(kernel, "kernel.sessions.send", id=id, text="work on it")
        await state(kernel, id, "working")
        withdrawn = await change(kernel, id, "model", "claude-sonnet-5-5[1m]")
        await call(kernel, "kernel.sessions.withdrawChange", id=id, kind="model")
        waiting = await change(kernel, id, "effort", "medium")
        await anyio.sleep(1)
        early = said(machine)
        await call(kernel, "kernel.sessions.stop", id=id)
        with anyio.fail_after(30):
            while (done := await call(kernel, "kernel.sessions.changes", id=id))["waiting"]:  # noqa: ASYNC110 - the API is polled
                await anyio.sleep(0.1)
        shown = await call(kernel, "kernel.sessions.get", id=id)

    assert (withdrawn["outcome"], waiting["outcome"]) == ("waiting", "waiting")
    assert early == []
    assert (done["last"]["kind"], done["last"]["outcome"]) == ("effort", "applied")
    assert (shown["model"], shown["effort"]) == (None, "medium")
    assert said(machine) == [
        "Set model to `Opus 5.5 (default)` for this session only with `medium` effort"
    ]
    assert kept(machine) == before


async def test_without_a_choice_for_this_session_claude_code_is_left_unchanged(
    claude_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = claude_machine
    monkeypatch.setenv("QOQPIT_FIXTURE_NO_SESSION_KEY", "1")
    before = kept(machine)
    kernel = Kernel(machine.data)
    async with kernel.running():
        id = await created(kernel, machine)
        refused = await change(kernel, id, "effort", "low")
        shown = await call(kernel, "kernel.sessions.get", id=id)
        await call(kernel, "kernel.sessions.send", id=id, text="After")
        after = await chat(kernel, id, 4, messages_only=True)

    assert refused["outcome"] == "failed"
    assert refused["reason"] == "Claude Code's picker did not offer this session only."
    assert shown["effort"] == "high"
    assert said(machine) == []
    assert after[-2:] == [("person", "After"), ("agent", "Echo: After")]
    assert kept(machine) == before


async def test_claude_code_starts_with_an_effort_mode_and_window_for_this_session_only(
    claude_machine: Machine,
) -> None:
    """The window nobody names is Claude Code's default for a new session, 400k."""
    machine = claude_machine
    before = kept(machine)
    kernel = Kernel(machine.data)
    async with kernel.running():
        made = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(machine.work),
            effort="max",
            permissionMode="acceptEdits",
        )
        await call(kernel, "kernel.sessions.send", id=made["id"], text="Hello")
        await chat(kernel, made["id"], 2)
        replied = await newest_reply(kernel, made["id"], ("claude-stand-in", "max"))
        command = stored_command(machine.data, made["id"])
        assert kept(machine) == before

    assert (made["effort"], made["permissionMode"], made["compact"]) == (
        "max",
        "acceptEdits",
        "400k",
    )
    assert replied == ("claude-stand-in", "max")
    for words in (
        ["--effort", "max"],
        ["--permission-mode", "acceptEdits"],
        ["--autocompact", "400000"],
    ):
        assert holds(command, words), command


async def test_a_look_takes_its_own_changes_picker_for_no_question_but_a_later_one_for_one(
    claude_machine: Machine, claude_place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plugin looks at the screen every 0.05 s for a minute after it began, as it does for
    five seconds. The stand-in keeps the picker of an effort change drawn, its keys unread,
    until the plugin has looked at it twice; then the person opens the picker in the terminal."""
    looks: list[float] = []
    look = PLUGIN.ClaudeSession._look  # noqa: SLF001 - the plugin's look at the screen, counted

    async def counted(session: object, pid: int | None = None) -> None:
        await look(session, pid)
        looks.append(anyio.current_time())

    monkeypatch.setattr(PLUGIN.ClaudeSession, "_look", counted)
    harness = claude_code(start=10, quiet=60)
    running = await started(harness, claude_place, LaunchRequest("s1", str(claude_machine.work)))
    assert running.terminal is not None
    keys = TerminalKeys(claude_place, running.terminal, 10)
    outcomes: list[ChangeOutcome] = []
    async with harness.open(running, claude_place) as session:
        assert isinstance(session, ChangingSession)
        assert await keys.until(lambda screen: PLUGIN.box_text(screen) == "", 10)
        assert await session.send("Hello") == "delivered"
        await take(session.events(), 2)
        await until(session, "idle")
        (claude_machine.home / HOLD_PICKER).touch()
        async with anyio.create_task_group() as tasks:

            async def changed() -> None:
                outcomes.append(await session.change(Change("effort", "low")))

            tasks.start_soon(changed)
            assert await keys.until(lambda screen: b"Select model" in screen, 10)
            seen = len(looks)
            with anyio.fail_after(10):
                while len(looks) < seen + 2:  # noqa: ASYNC110 - the looks are counted
                    await anyio.sleep(0.01)
            during = await session.state()
            (claude_machine.home / HOLD_PICKER).unlink()
        after = await session.state()
        await keys.press(b"/model", ENTER)
        await until(session, "waiting", "question")
        await keys.press(ESCAPE)
        await until(session, "idle")
    await claude_place.end("s1")

    assert [(outcome.result, outcome.effort) for outcome in outcomes] == [("applied", "low")]
    assert (during.activity, during.waiting_for) == ("idle", None)
    assert (after.activity, after.waiting_for) == ("idle", None)

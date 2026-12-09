"""A running Copilot session's model and reasoning effort, changed through the public API in the
stand-in for that session only: `/model --session` for the model, its picker for the effort,
once the agent is idle, withdrawn, confirmed by its screen while it keeps no log, and failed
where Copilot does not confirm it."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.testing.start_choices import holds
from tests.places import own_tmux
from tests.sessions import newest_reply, stored_command
from tests.test_codex_local import chat, state

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli", "measure_plugin_launchers")]
CONFIG = '{"model": "fixture-native"}\n'


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@asynccontextmanager
async def copilot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Kernel]:
    data, work, home = tmp_path / "data", tmp_path / "work", tmp_path / "copilot-home"
    work.mkdir()
    home.mkdir()
    (home / "config.json").write_text(CONFIG)
    monkeypatch.setenv("COPILOT_HOME", str(home))
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            yield kernel
    assert (home / "config.json").read_text() == CONFIG


async def created(kernel: Kernel, folder: Path) -> str:
    params = {"place": "local", "folder": str(folder / "work"), "harness": "copilot"}
    id: str = (await kernel.call("kernel.sessions.create", params))["id"]
    await kernel.call("kernel.sessions.send", {"id": id, "text": "Hello"})
    await chat(kernel, id, 2)
    await state(kernel, id, "idle")
    await newest_reply(kernel, id, ("fixture-native", "medium"))
    return id


async def change(kernel: Kernel, id: str, kind: str, value: str) -> dict[str, Any]:
    answer: dict[str, Any] = await kernel.call(
        "kernel.sessions.change", {"id": id, "kind": kind, "value": value}
    )
    return answer


def changes(folder: Path) -> list[tuple[str, str]]:
    found = []
    for log in (folder / "copilot-home" / "session-state").rglob("events.jsonl"):
        for line in log.read_text().splitlines():
            if '"session.model_change"' in line:
                data = json.loads(line)["data"]
                found.append((data["newModel"], data["reasoningEffort"]))
    return found


async def test_an_idle_copilot_changes_its_effort_and_model_for_this_session_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with copilot(tmp_path, monkeypatch) as kernel:
        id = await created(kernel, tmp_path)
        options = await kernel.call("kernel.sessions.changes", {"id": id})
        low = await change(kernel, id, "effort", "low")
        other = await change(kernel, id, "model", "fixture-other")
        shown = await kernel.call("kernel.sessions.get", {"id": id})
        await kernel.call("kernel.sessions.send", {"id": id, "text": "After"})
        await chat(kernel, id, 4)
        replied = await newest_reply(kernel, id, ("fixture-other", "low"))

    assert options["kinds"] == ["model", "effort", "compaction"]
    assert [(a["outcome"], a["reason"]) for a in (low, other)] == [("applied", None)] * 2
    assert (shown["model"], shown["effort"]) == ("fixture-other", "low")
    assert changes(tmp_path) == [
        ("fixture-native", "low"),
        ("fixture-other", "high"),
        ("fixture-other", "low"),
    ]
    assert replied == ("fixture-other", "low")


async def test_a_change_waits_while_copilot_works_and_a_withdrawn_one_is_never_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with copilot(tmp_path, monkeypatch) as kernel:
        id = await created(kernel, tmp_path)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "work"})
        await state(kernel, id, "working")
        withdrawn = await change(kernel, id, "model", "fixture-other")
        await kernel.call("kernel.sessions.withdrawChange", {"id": id, "kind": "model"})
        waiting = await change(kernel, id, "effort", "high")
        await anyio.sleep(1)
        before = changes(tmp_path)
        await kernel.call("kernel.sessions.stop", {"id": id})
        with anyio.fail_after(30):
            while (done := await kernel.call("kernel.sessions.changes", {"id": id}))["waiting"]:  # noqa: ASYNC110 - the API is polled
                await anyio.sleep(0.1)
        shown = await kernel.call("kernel.sessions.get", {"id": id})

    assert (withdrawn["outcome"], waiting["outcome"]) == ("waiting", "waiting")
    assert before == []
    assert (done["last"]["kind"], done["last"]["outcome"]) == ("effort", "applied")
    assert shown["effort"] == "high"
    assert changes(tmp_path) == [("fixture-native", "high")]


async def test_a_model_copilot_does_not_confirm_is_shown_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QOQPIT_FIXTURE_COPILOT_IGNORES_MODEL", "1")
    async with copilot(tmp_path, monkeypatch) as kernel:
        id = await created(kernel, tmp_path)
        failed = await change(kernel, id, "model", "fixture-other")
        shown = await kernel.call("kernel.sessions.get", {"id": id})
        await kernel.call("kernel.sessions.send", {"id": id, "text": "After"})
        # The failure's notice is in the chat too: the answer is its fifth entry.
        conversation = await chat(kernel, id, 5)

    assert (failed["outcome"], failed["reason"]) == (
        "failed",
        "GitHub Copilot did not confirm the model.",
    )
    assert shown["model"] is None
    assert conversation == [
        ("person", "Hello"),
        ("agent", "Echo: Hello"),
        ("kernel", f"Model was not set to Fixture other: {failed['reason']}"),
        ("person", "After"),
        ("agent", "Echo: After"),
    ]
    assert changes(tmp_path) == []


async def test_before_copilot_keeps_its_log_the_change_it_shows_is_its_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QOQPIT_FIXTURE_COPILOT_LOG_LATER", "1")
    async with copilot(tmp_path, monkeypatch) as kernel:
        id = await created(kernel, tmp_path)
        other = await change(kernel, id, "model", "fixture-other")
        shown = await kernel.call("kernel.sessions.get", {"id": id})
        await kernel.call("kernel.sessions.send", {"id": id, "text": "After"})
        await chat(kernel, id, 4)
        replied = await newest_reply(kernel, id, ("fixture-other", "medium"))

    assert (other["outcome"], other["reason"]) == ("applied", None)
    assert (shown["model"], shown["effort"]) == ("fixture-other", "medium")
    assert changes(tmp_path) == []
    assert replied == ("fixture-other", "medium")


async def test_copilot_starts_with_an_effort_and_a_permission_mode_for_this_session_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with copilot(tmp_path, monkeypatch) as kernel:
        params = {"place": "local", "folder": str(tmp_path / "work"), "harness": "copilot"}
        made = await kernel.call(
            "kernel.sessions.create", params | {"effort": "high", "permissionMode": "allow-tools"}
        )
        await kernel.call("kernel.sessions.send", {"id": made["id"], "text": "Hello"})
        await chat(kernel, made["id"], 2)
        replied = await newest_reply(kernel, made["id"], ("fixture-native", "high"))
        command = stored_command(tmp_path / "data", made["id"])

    assert (made["effort"], made["permissionMode"]) == ("high", "allow-tools")
    assert replied == ("fixture-native", "high")
    assert holds(command, ["--reasoning-effort", "high"])
    assert "--allow-all-tools" in command
    assert changes(tmp_path) == []

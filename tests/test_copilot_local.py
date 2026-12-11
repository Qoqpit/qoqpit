import base64
import json
import os
import sys
from contextlib import suppress
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.api.table import INPUT_UNCERTAIN, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Capabilities, Launch, LaunchRequest
from qoqpit.kernel.message_envelopes import INSTRUCTIONS as MESSAGE_INSTRUCTIONS
from qoqpit.kernel.notes import INSTRUCTIONS as NOTE_INSTRUCTIONS
from qoqpit.kernel.page_command_records import INSTRUCTIONS as PAGE_INSTRUCTIONS
from qoqpit.kernel.places import PLACES, Place
from qoqpit.testing.fake_harness import FakeHarness
from tests.copilot_stand_in import IDLE
from tests.places import own_tmux
from tests.sessions import newest_reply
from tests.test_codex_local import chat, state, usage_of

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli", "measure_plugin_launchers")]
LONG_LINE = "Review these synthetic examples. " + " ".join(
    f"sample {index:02d}" for index in range(1, 17)
)
PANE_PREFIX = "x" * 76  # The prompt takes two of the pane's 78 columns.
TALL = f"{' '.join([LONG_LINE] * 3)}\n\n{' '.join([LONG_LINE] * 3)}"
"""A message taller than Copilot's box in 80 columns and 24 rows, which shows its last rows."""


class EnvironmentReader(FakeHarness):
    async def launch(self, request: LaunchRequest, place: Place) -> Launch:  # noqa: ARG002 - no files to prepare
        read = (
            "import os; from pathlib import Path; "
            "Path('received').write_text(os.environ['GH_TOKEN'])"
        )
        return Launch([sys.executable, "-c", read], request.folder)


async def test_copilot_session_without_a_kind_gets_every_command_guide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "copilot-home"))
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            params = {"place": "local", "folder": str(tmp_path), "harness": "copilot"}
            started = await kernel.call("kernel.sessions.create", params)
            assert started["kind"] is None
            id = started["id"]
            await kernel.call("kernel.sessions.send", {"id": id, "text": "show profile"})
            guides = f"{NOTE_INSTRUCTIONS}\n\n{MESSAGE_INSTRUCTIONS}\n\n{PAGE_INSTRUCTIONS}"
            assert (await chat(kernel, id, 2))[-1] == ("agent", f"Echo: {guides}")
            await kernel.call("kernel.sessions.end", {"id": id})


async def test_copilot_through_the_api_keeps_its_conversation_kind_and_usage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = tmp_path / "data"
    work = tmp_path / "work"
    home = tmp_path / "copilot-home"
    work.mkdir()
    home.mkdir()
    default = home / "settings.json"
    default.write_text('{"defaultMode":"interactive"}\n')
    kind = data / "agent-kinds" / "test" / "AGENT.md"
    kind.parent.mkdir(parents=True)
    kind.write_text("---\nname: Fixture\n---\nOriginal instructions\n")
    monkeypatch.setenv("COPILOT_HOME", str(home))
    monkeypatch.setenv("GH_TOKEN", "synthetic-token")
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            params = {"place": "local", "folder": str(work), "harness": "copilot", "kind": "test"}
            started = await kernel.call("kernel.sessions.create", params)
            id = started["id"]
            await kernel.call("kernel.sessions.send", {"id": id, "text": "show instructions"})
            assert (await chat(kernel, id, 2))[-1] == ("agent", "Echo: Original instructions")

            await kernel.call("kernel.sessions.send", {"id": id, "text": "permission"})
            waiting = await state(kernel, id, "waiting")
            assert waiting["waitingFor"] == "permission"
            await wait_for_copilot_screen(
                kernel,
                {"place": "local", "name": str(started["terminal"])},
                b"Do you want to run this command?",
            )
            log = home / "session-state" / started["conversation"] / "events.jsonl"
            [request] = permission_events(log, "permission.requested")
            await kernel.call("kernel.sessions.stop", {"id": id})
            await state(kernel, id, "idle")
            assert permission_events(log, "permission.completed") == [
                {"requestId": request["requestId"], "result": {"kind": "cancelled"}}
            ]
            await kernel.call("kernel.sessions.send", {"id": id, "text": "work"})
            await state(kernel, id, "working")
            await kernel.call("kernel.sessions.stop", {"id": id})
            await state(kernel, id, "idle")

            place = kernel.contributions.of(PLACES)["local"].implementation
            async with place.attach(started["terminal"]) as terminal:
                await terminal.send(b"\x04")
            stopped = await state(kernel, id, "interrupted")
            kind.write_text("---\nname: Fixture\n---\nChanged instructions\n")
            resumed = await kernel.call("kernel.sessions.resume", {"id": id})
            assert resumed["conversation"] == stopped["conversation"] == started["conversation"]
            await kernel.call("kernel.sessions.send", {"id": id, "text": "show instructions"})
            assert (await chat(kernel, id, 6, messages_only=True))[-2:] == [
                ("person", "show instructions"),
                ("agent", "Echo: Original instructions"),
            ]
            with anyio.fail_after(10):
                while (await usage_of(kernel, id))["tokens"]["input"] != 120:  # noqa: ASYNC110 - poll the public API
                    await anyio.sleep(0.05)
            assert (
                (await usage_of(kernel, id))["tokens"],
                await newest_reply(kernel, id, ("fixture-native", "medium")),
            ) == (
                {"input": 120, "freshInput": 20, "cacheRead": 60, "cacheWrite": 40, "output": 10},
                ("fixture-native", "medium"),
            )
            await kernel.call("kernel.sessions.end", {"id": id})
            await state(kernel, id, "ended")

            await check_environment(kernel, work)
    assert default.read_text() == '{"defaultMode":"interactive"}\n'


def permission_events(log: Path, kind: str) -> list[dict[str, object]]:
    events = (json.loads(line) for line in log.read_text().splitlines())
    return [event["data"] for event in events if event["type"] == kind]


async def check_environment(kernel: Kernel, work: Path) -> None:
    observer = EnvironmentReader(
        "environment-reader",
        capabilities=Capabilities(terminal=True, resume=False, reports_state=False),
    )
    kernel.contributions.add(HARNESSES, "test", observer)
    read = await kernel.call(
        "kernel.sessions.create", {"harness": observer.id, "place": "local", "folder": str(work)}
    )
    output = work / "received"
    with anyio.fail_after(5):
        while True:
            with suppress(FileNotFoundError):
                if received := output.read_text():
                    break
            await anyio.sleep(0.02)
    assert received == os.environ["GH_TOKEN"] == "synthetic-token"
    await kernel.call("kernel.sessions.end", {"id": read["id"]})


@pytest.mark.parametrize("width", [78, 440])
@pytest.mark.parametrize(
    "text",
    [LONG_LINE, LONG_LINE[:100] + "\n  " + LONG_LINE[100:]],
    ids=["single-line", "multiline"],
)
async def test_copilot_sends_wrapped_text_verbatim_once(
    tmp_path: Path, width: int, text: str
) -> None:
    data = tmp_path / "data"
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            id, _ = await copilot_at_width(kernel, tmp_path, width)
            sent = await kernel.call("kernel.sessions.send", {"id": id, "text": text})
            assert sent["delivery"] == "delivered"
            assert await chat(kernel, id, 2, messages_only=True) == [
                ("person", text),
                ("agent", f"Echo: {text}"),
            ]
            await kernel.call("kernel.sessions.end", {"id": id})


async def test_copilot_sends_a_message_taller_than_its_box_once_at_the_default_size(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data"
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            started = await kernel.call(
                "kernel.sessions.create",
                {"place": "local", "folder": str(tmp_path), "harness": "copilot"},
            )
            id = started["id"]
            terminal = {"place": "local", "name": str(started["terminal"])}
            await wait_for_copilot_screen(kernel, terminal, IDLE.encode())
            place = kernel.contributions.of(PLACES)["local"].implementation
            terminals = await place.terminals()
            assert [(t.width, t.height) for t in terminals if t.name == terminal["name"]] == [
                (80, 24)
            ]
            sent = await kernel.call("kernel.sessions.send", {"id": id, "text": TALL})
            assert sent["delivery"] == "delivered"
            assert await chat(kernel, id, 2, messages_only=True) == [
                ("person", TALL),
                ("agent", f"Echo: {TALL}"),
            ]
            await kernel.call("kernel.sessions.end", {"id": id})


@pytest.mark.parametrize(
    ("text", "replacement"),
    [
        (PANE_PREFIX + "\ntail", PANE_PREFIX + "  tail"),
        ("Keep this draft unchanged", "Keep this draft unchanged "),
        (TALL, LONG_LINE),
    ],
    ids=["same-visual-rows", "added-space", "only-the-end-of-a-tall-message"],
)
async def test_copilot_refuses_a_changed_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, replacement: str
) -> None:
    data = tmp_path / "data"
    home = tmp_path / "copilot-home"
    home.mkdir()
    (home / "replace-next-paste").write_text(replacement)
    monkeypatch.setenv("COPILOT_HOME", str(home))
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            id, terminal = await copilot_at_width(kernel, tmp_path, 78)
            with pytest.raises(RpcError) as unconfirmed:
                await kernel.call("kernel.sessions.send", {"id": id, "text": text})
            assert unconfirmed.value.code == INPUT_UNCERTAIN
            assert "Review or clear" in unconfirmed.value.data["reason"]
            page = await kernel.call("kernel.sessions.chat", {"id": id})
            assert page["events"] == []
            [waiting] = page["waiting"]
            assert waiting["id"] == unconfirmed.value.data["event"]
            assert waiting["text"] == text
            assert waiting["uncertain"]

            enter = base64.b64encode(b"\r").decode()
            await kernel.call("kernel.terminals.send", terminal | {"data": enter})
            # Other words sent from the box leave the message not delivered; the same words
            # with a space added are the message itself.
            other = replacement.strip() != text.strip()
            assert await chat(kernel, id, 2 + other, messages_only=True) == [
                *([("person", text)] if other else []),
                ("person", replacement),
                ("agent", f"Echo: {replacement}"),
            ]
            page = await kernel.call("kernel.sessions.chat", {"id": id})
            assert page["waiting"] == []
            await kernel.call("kernel.sessions.end", {"id": id})


async def test_copilot_leaves_an_existing_terminal_draft_alone(tmp_path: Path) -> None:
    data = tmp_path / "data"
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            id, terminal = await copilot_at_width(kernel, tmp_path, 78)
            draft = b"\x1b[200~This is my terminal draft.\x1b[201~"
            await kernel.call(
                "kernel.terminals.send", terminal | {"data": base64.b64encode(draft).decode()}
            )
            await wait_for_copilot_screen(kernel, terminal, b"This is my terminal draft.")
            sent = await kernel.call("kernel.sessions.send", {"id": id, "text": LONG_LINE})
            assert sent["delivery"] == "queued"
            await wait_for_copilot_screen(kernel, terminal, b"This is my terminal draft.")
            assert (await kernel.call("kernel.sessions.chat", {"id": id}))["events"] == []
            await kernel.call("kernel.sessions.end", {"id": id})


async def copilot_at_width(kernel: Kernel, folder: Path, width: int) -> tuple[str, dict[str, str]]:
    started = await kernel.call(
        "kernel.sessions.create", {"place": "local", "folder": str(folder), "harness": "copilot"}
    )
    id: str = started["id"]
    terminal = {"place": "local", "name": str(started["terminal"])}
    await kernel.call("kernel.terminals.resize", terminal | {"width": width, "height": 26})
    await wait_for_copilot_screen(kernel, terminal, IDLE.encode())
    return id, terminal


async def wait_for_copilot_screen(kernel: Kernel, terminal: dict[str, str], needle: bytes) -> None:
    place = kernel.contributions.of(PLACES)[terminal["place"]].implementation
    with anyio.fail_after(5):
        while True:
            async with place.attach(terminal["name"]) as attachment:
                if needle in await attachment.read():
                    return
            await anyio.sleep(0.02)

import os
import sys
from contextlib import suppress
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Capabilities, Launch, LaunchRequest
from qoqpit.kernel.message_envelopes import INSTRUCTIONS as MESSAGE_INSTRUCTIONS
from qoqpit.kernel.notes import INSTRUCTIONS as NOTE_INSTRUCTIONS
from qoqpit.kernel.places import PLACES, Place
from qoqpit.testing.fake_harness import FakeHarness
from tests.places import own_tmux
from tests.test_codex_local import chat, state, usage_of

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli", "measure_plugin_launchers")]


class EnvironmentReader(FakeHarness):
    async def launch(self, request: LaunchRequest, place: Place) -> Launch:  # noqa: ARG002 - no files to prepare
        read = (
            "import os; from pathlib import Path; "
            "Path('received').write_text(os.environ['GH_TOKEN'])"
        )
        return Launch([sys.executable, "-c", read], request.folder)


async def test_copilot_session_without_a_kind_gets_both_command_guides(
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
            guides = f"{NOTE_INSTRUCTIONS}\n\n{MESSAGE_INSTRUCTIONS}"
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
            await kernel.call("kernel.sessions.stop", {"id": id})
            await state(kernel, id, "idle")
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
            assert (await usage_of(kernel, id))["tokens"] == {
                "input": 120,
                "freshInput": 20,
                "cacheRead": 60,
                "cacheWrite": 40,
                "output": 10,
            }
            await kernel.call("kernel.sessions.end", {"id": id})
            await state(kernel, id, "ended")

            await check_environment(kernel, work)
    assert default.read_text() == '{"defaultMode":"interactive"}\n'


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

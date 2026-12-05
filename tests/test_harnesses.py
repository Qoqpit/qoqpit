import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import AgentState, Launch, LaunchRequest, Running, Usage
from qoqpit.kernel.plugins import MANIFEST
from qoqpit.testing.fake_harness import FakeHarness, FakeSession, Finishes, Says, Step
from qoqpit.testing.harnesses import take, until
from qoqpit.testing.places import FakePlace
from tests.plugin_folders import HARNESS_GUIDE, write_guide_examples

SOURCE = Path(__file__).parents[1] / "src" / "qoqpit"
HARNESS_NAMES = re.compile(r"\b(claude|codex|copilot|gemini)\b", re.IGNORECASE)


def done(text: str) -> Sequence[Step]:
    return [Says(f"Done: {text}", Usage(f"reply to {text}", "fake-small", output=3)), Finishes()]


async def opened(harness: FakeHarness, place: FakePlace) -> Running:
    launch = await harness.launch(LaunchRequest("s1", "/work"), place)
    return Running("s1", launch)


@pytest.mark.anyio
async def test_a_fake_with_an_answer_answers_each_message_by_itself() -> None:
    harness, place = FakeHarness(answer=done), FakePlace()
    async with harness.open(await opened(harness, place), place) as session:
        assert await session.send("Fix it.") == "delivered"

        assert [event.text for event in await take(session.events(), 2)] == [
            "Fix it.",
            "Done: Fix it.",
        ]
        assert (await session.state()).activity == "idle"
        assert await session.usage() == [Usage("reply to Fix it.", "fake-small", output=3)]


@pytest.mark.anyio
async def test_a_fake_with_an_answer_takes_a_queued_message_when_its_turn_ends() -> None:
    harness, place = FakeHarness(answer=lambda _text: []), FakePlace()
    async with harness.open(await opened(harness, place), place) as session:
        await session.send("Fix it.")
        assert await session.send("Lint it.") == "queued"

        harness.session("s1").play(*done("Fix it."))

        events = await take(session.events(), 3)
        assert [event.text for event in events] == ["Fix it.", "Done: Fix it.", "Lint it."]
        assert harness.session("s1").queue == []


@pytest.mark.anyio
async def test_a_fake_with_an_answer_stops_when_told() -> None:
    harness, place = FakeHarness(answer=lambda _text: []), FakePlace()
    async with harness.open(await opened(harness, place), place) as session:
        await session.send("Fix it.")
        await until(session, "working")

        await session.stop()

        assert (await session.state()).activity == "idle"
        assert harness.session("s1").stops == 1


@pytest.mark.anyio
async def test_a_fake_session_is_kept_by_its_id() -> None:
    harness, place = FakeHarness(), FakePlace()
    running = await opened(harness, place)
    async with harness.open(running, place) as session:
        harness.session("s1").play(*done("x"))
    async with harness.open(running, place) as again:
        assert again is session
        assert isinstance(harness.session("s1"), FakeSession)


@pytest.mark.anyio
async def test_a_fake_launch_names_the_model_and_the_resumed_conversation() -> None:
    request = LaunchRequest("s1", "/work", "fake-large", resume="earlier")

    launch = await FakeHarness().launch(request, FakePlace())

    assert launch.command[-3:] == ["--resume", "--model", "fake-large"]
    assert launch.conversation == "earlier"
    assert launch.environment["FAKE_SESSION"] == "s1"


def test_an_agent_waits_for_something_exactly_while_it_is_waiting() -> None:
    now = datetime.now(UTC)
    with pytest.raises(ValueError, match="waits"):
        AgentState("waiting", now)
    with pytest.raises(ValueError, match="waits"):
        AgentState("idle", now, "question")
    assert AgentState("waiting", now, "permission").waiting_for == "permission"


def test_a_launch_needs_a_command_and_runs_in_a_terminal_as_given() -> None:
    with pytest.raises(ValueError, match="command"):
        Launch([], "/work")

    terminal = Launch(["agent", "--fast"], "/work", {"A": "1"}).terminal("s1", 120, 40)

    assert (terminal.name, list(terminal.command), terminal.folder) == (
        "s1",
        ["agent", "--fast"],
        "/work",
    )
    assert (dict(terminal.environment), terminal.width, terminal.height) == ({"A": "1"}, 120, 40)


@pytest.mark.anyio
async def test_a_plugin_gives_a_harness_and_withdraws_it_when_disabled(tmp_path: Path) -> None:
    write_guide_examples(tmp_path / "plugins", HARNESS_GUIDE)
    kernel = Kernel(tmp_path)
    await kernel.start()

    listed = await kernel.call("kernel.harnesses.list")
    assert [(h["id"], h["plugin"]) for h in listed["harnesses"]] == [
        ("claude-code", "claude-code"),
        ("codex", "codex"),
        ("copilot", "copilot"),
        ("log-agent", "log-agent"),
    ]

    await kernel.call("kernel.plugins.disable", {"id": "log-agent"})
    listed = await kernel.call("kernel.harnesses.list")
    assert [h["id"] for h in listed["harnesses"]] == ["claude-code", "codex", "copilot"]


def harness_plugin(path: Path) -> bool:
    for folder in path.parents:
        manifest = folder / MANIFEST
        if manifest.is_file():
            return "[contributes.harnesses]" in manifest.read_text()
    return False


def test_no_harness_is_named_outside_harness_plugins() -> None:
    named = [
        str(path.relative_to(SOURCE))
        for path in SOURCE.rglob("*")
        if path.is_file()
        and path.suffix in {".py", ".md", ".toml", ".html", ".js", ".css"}
        and not harness_plugin(path)
        and HARNESS_NAMES.search(path.read_text(encoding="utf-8"))
    ]

    assert named == []

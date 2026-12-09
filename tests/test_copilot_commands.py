"""Copilot's commands and skills: its own commands, those that open a menu in the terminal
marked, then the enabled skills `copilot skill list --json` gives in the session's folder,
under the Copilot home its session events are kept in, a plugin's as `<plugin>:<skill>`;
asked in the background once wanted, never waited for, asked again only once old, and
output that is no list or a failed run keeps what was read before."""

import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import anyio
import pytest

from qoqpit.kernel.harness_commands import Command, CommandSession
from qoqpit.kernel.harnesses import LaunchRequest, Running
from qoqpit.kernel.places import CommandResult
from qoqpit.kernel.plugins import BUILT_IN
from tests.test_claude_code_commands import until_listed
from tests.test_copilot import CopilotPlace

pytestmark = pytest.mark.anyio
LISTED = (Path(__file__).parent / "fixtures" / "copilot" / "skill-list.json").read_bytes()
SKILLS = ["release-notes", "acme:deploy"]


def load(name: str) -> ModuleType:
    path = BUILT_IN / "copilot" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"copilot_{name}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


COMMANDS = load("commands")
PLUGIN = load("plugin")


class SkillPlace(CopilotPlace):
    """A place whose Copilot lists the skills given, or fails."""

    def __init__(self, output: bytes, exit_code: int = 0) -> None:
        super().__init__()
        self.output, self.exit_code = output, exit_code
        self.asked: list[tuple[tuple[str, ...], str | None]] = []

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if list(command[-4:]) == ["copilot", "skill", "list", "--json"]:
            self.asked.append((tuple(command), folder))
            return CommandResult(self.exit_code, self.output, b"", timed_out=False)
        return await super().run(command, time_limit, folder)


def test_the_list_gives_the_enabled_skills_a_plugin_s_under_its_name() -> None:
    skills = COMMANDS.skills_of(LISTED)

    assert skills == [
        Command("release-notes", "Write release notes from the merged pull requests", "skill"),
        Command("acme:deploy", "Deploy the shop", "skill", plugin="acme"),
    ]
    assert COMMANDS.skills_of(b"copilot: unknown command") is None
    assert COMMANDS.skills_of(json.dumps({"skills": []}).encode()) is None


def test_its_own_commands_mark_those_that_open_a_menu_in_the_terminal() -> None:
    own: tuple[Command, ...] = COMMANDS.OWN
    by_name = {command.name: command for command in own}

    assert all(command.built_in and command.sign == "/" for command in own)
    assert {"model", "compact", "skills", "exit"} <= by_name.keys()
    assert all(by_name[name].menu for name in ("model", "resume", "skills"))
    assert not by_name["compact"].menu


async def opened(place: SkillPlace) -> tuple[Any, Running]:
    harness = PLUGIN.Copilot(poll=0.02)
    request = LaunchRequest("s1", "/work")
    launch = await harness.launch(request, place)
    terminal = (await place.start(launch.terminal(request.session))).name
    return harness, Running(request.session, launch, terminal)


async def test_the_session_asks_copilot_in_its_folder_once_wanted_and_again_only_once_old(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place = SkillPlace(LISTED)
    harness, running = await opened(place)
    async with harness.open(running, place) as session:
        skills = session.skills
        assert isinstance(session, CommandSession)
        with anyio.fail_after(1):
            at_once = list(await session.commands())
        listed = await until_listed(session, "acme:deploy")
        await session.commands()
        await anyio.sleep(0.2)
        asked_once = list(place.asked)
        place.output = b"[]"
        place.exit_code = 1
        monkeypatch.setattr(skills, "asked", -1e9)
        await session.commands()
        with anyio.fail_after(2):
            while len(place.asked) < 2:  # noqa: ASYNC110 - the list is asked in the background
                await anyio.sleep(0.02)
        await anyio.sleep(0.1)
        kept = list(await session.commands())

    assert at_once == list(COMMANDS.OWN)
    assert [c.name for c in listed if not c.built_in] == SKILLS
    command = ("env", "COPILOT_HOME=/", "copilot", "skill", "list", "--json")
    assert asked_once == [(command, "/work")]
    assert [c.name for c in kept if not c.built_in] == SKILLS

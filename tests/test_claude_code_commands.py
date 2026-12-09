"""Claude Code's commands and skills: its own commands, those that open a menu in the terminal
marked, then the skills its transcript lists for the session, a plugin's as `<plugin>:<name>`
and one listed by its name alone, which win where a name is in both; read as the transcript
is followed, a newer listing adding to an earlier one, and a side task's left out."""

from typing import Any

import anyio
import pytest

from qoqpit.kernel.harness_commands import Command, CommandSession
from qoqpit.kernel.harnesses import LaunchRequest
from qoqpit.testing.places import FakePlace
from tests.claude_code import claude_code, load
from tests.test_claude_code import launched

pytestmark = pytest.mark.anyio
COMMANDS = load("commands")
FIRST = {
    "type": "skill_listing",
    "content": "- release-notes: Write release notes from the merged pull requests\n"
    "- acme:deploy: Deploy the shop\n"
    "- review: Review the changes, as the project's skill\n"
    "- terse\n"
    "Not a skill: the listing's own words",
    "names": ["release-notes", "acme:deploy", "review", "terse"],
}
LATER = {"type": "skill_listing", "content": "- monthly-report: Write the monthly report"}
ASIDE = {"type": "skill_listing", "content": "- hidden: A side task's skill"}


def names(commands: list[Command]) -> list[str]:
    return [command.name for command in commands]


def test_a_listing_entry_gives_its_skills_and_nothing_else_does() -> None:
    read = COMMANDS.listed_skills

    skills = read({"type": "attachment", "attachment": FIRST})

    assert skills == [
        Command("release-notes", "Write release notes from the merged pull requests", "skill"),
        Command("acme:deploy", "Deploy the shop", "skill", plugin="acme"),
        Command("review", "Review the changes, as the project's skill", "skill"),
        Command("terse", "", "skill"),
    ]
    assert read({"type": "attachment", "attachment": {"type": "queued_command"}}) is None
    assert read({"type": "attachment", "attachment": ASIDE, "isSidechain": True}) is None
    assert read({"type": "user", "message": {"content": "- release-notes: no"}}) is None


def test_its_own_commands_mark_those_that_open_a_menu_in_the_terminal() -> None:
    own: tuple[Command, ...] = COMMANDS.OWN
    by_name = {command.name: command for command in own}

    assert all(command.built_in and command.sign == "/" for command in own)
    assert {"compact", "clear", "model", "resume", "context", "exit"} <= by_name.keys()
    assert all(by_name[name].menu for name in ("model", "resume", "config", "permissions"))
    assert not by_name["compact"].menu
    assert not by_name["clear"].menu


async def test_the_session_lists_its_own_commands_then_the_skills_its_transcript_lists() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        assert isinstance(session, CommandSession)
        before = names(list(await session.commands()))
        driver.entry("attachment", attachment=FIRST)
        driver.entry("attachment", attachment=ASIDE, isSidechain=True)
        driver.entry("attachment", attachment=LATER)
        listed = await until_listed(session, "monthly-report")

    assert before == [command.name for command in COMMANDS.OWN]
    skills = [command for command in listed if not command.built_in]
    assert names(skills) == ["release-notes", "acme:deploy", "review", "terse", "monthly-report"]
    assert "review" not in names([command for command in listed if command.built_in])
    assert names(listed)[: len(before) - 1] == [name for name in before if name != "review"]


async def until_listed(session: Any, name: str) -> list[Command]:
    """What the session lists once it lists `name`, which the harness reads meanwhile."""
    listed: list[Command] = []
    with anyio.fail_after(5):
        while name not in names(listed):
            await anyio.sleep(0.02)
            listed = list(await session.commands())
    return listed

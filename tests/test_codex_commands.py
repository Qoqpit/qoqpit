"""Codex's commands and skills: its own commands after a slash, those that open a menu in the
terminal marked, then its skills after a dollar sign as its rollout tells the model of them,
in the `<skills_instructions>` of Codex 0.169.0 or the `world_state` of 0.174.0, the newest
list winning; the recorded rollout, whose lists are shortened, gives its own commands alone."""

import pytest

from qoqpit.kernel.harness_commands import Command, CommandSession
from qoqpit.kernel.harnesses import LaunchRequest
from qoqpit.testing.harness_events import take
from tests.codex import CodexPlace, codex, load, recorded
from tests.test_claude_code_commands import until_listed
from tests.test_codex import launched

pytestmark = pytest.mark.anyio
COMMANDS = load("commands")
LISTED = (
    "## Skills\nA skill is a set of instructions.\n### Available skills\n"
    "- refactor: Tidy a module without changing what it does"
    " (file: /home/a/.codex/skills/refactor/SKILL.md)\n"
    "- acme:release-notes: Write release notes (file: /p/acme/release-notes/SKILL.md)\n"
    "- broken line without a file\n"
    "### How to use skills\n- not: a skill (file: /x)\n"
)
OLD = {
    "type": "message",
    "role": "developer",
    "content": [
        {"type": "input_text", "text": f"<skills_instructions>\n{LISTED}</skills_instructions>"}
    ],
}
NEW = {
    "full": True,
    "state": {"host_skills": {"body": "### Available skills\n- deploy: Deploy it (file: /d)\n"}},
}


def skills(commands: list[Command]) -> list[tuple[str, str, str | None]]:
    return [(c.sign + c.name, c.description, c.plugin) for c in commands if not c.built_in]


def test_the_rollout_s_lists_give_skills_after_a_dollar_and_nothing_else_does() -> None:
    told, skills_in = COMMANDS.told, COMMANDS.skills_in

    old = told({"type": "response_item", "payload": OLD})
    new = told({"type": "world_state", "payload": NEW})

    assert old is not None
    assert new is not None
    assert skills(skills_in(old)) == [
        ("$refactor", "Tidy a module without changing what it does", None),
        ("$acme:release-notes", "Write release notes", "acme"),
    ]
    assert skills(skills_in(new)) == [("$deploy", "Deploy it", None)]
    shortened = {"full": True, "state": {"host_skills": {"body": "(shortened for the fixture)"}}}
    assert told({"type": "world_state", "payload": shortened}) is None
    assert told({"type": "event_msg", "payload": {"type": "task_started"}}) is None


def test_its_own_commands_mark_those_that_open_a_menu_in_the_terminal() -> None:
    own: tuple[Command, ...] = COMMANDS.OWN
    by_name = {command.name: command for command in own}

    assert all(command.built_in and command.sign == "/" for command in own)
    assert {"model", "compact", "review", "skills", "exit"} <= by_name.keys()
    assert all(by_name[name].menu for name in ("model", "permissions", "resume"))
    assert not by_name["compact"].menu


async def test_the_session_lists_its_own_commands_then_the_newest_skills_read() -> None:
    place, harness = CodexPlace(), codex()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work/fixture"))
    place.write_file(driver.path, recorded("rollout.jsonl"))
    place.rollouts[place.terminals_by_name["s1"].info.pid or 0] = [driver.path]
    async with harness.open(running, place) as session:
        assert isinstance(session, CommandSession)
        await take(session.events(), 16)
        recorded_only = list(await session.commands())
        driver.line("response_item", OLD)
        first = await until_listed(session, "refactor")
        driver.line("world_state", NEW)
        newest = await until_listed(session, "deploy")

    assert recorded_only == list(COMMANDS.OWN)
    assert skills(first) == [
        ("$refactor", "Tidy a module without changing what it does", None),
        ("$acme:release-notes", "Write release notes", "acme"),
    ]
    assert skills(newest) == [("$deploy", "Deploy it", None)]

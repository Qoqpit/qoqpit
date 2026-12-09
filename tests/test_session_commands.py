"""The commands and skills a session's agent takes, through the public API: what its harness
tells, each name once per sign with a description of one line, nothing while its agent does
not run, a harness that fails or is slow listing nothing, and an unknown session refused."""

from collections.abc import Sequence

import anyio
import pytest

from qoqpit.kernel import command_methods
from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.harness_commands import Command
from qoqpit.testing.fake_harness import FakeHarness
from tests.sessions import create, refusal
from tests.test_model_sources import running

pytestmark = pytest.mark.anyio
OFFERED = [
    Command("compact", "Summarize the conversation", built_in=True),
    Command("model", "Choose the model", built_in=True, menu=True),
    Command("release-notes", "Write release notes\nfrom the merged pull requests", "skill"),
    Command("acme:deploy", "Deploy the shop", "skill", plugin="acme"),
    Command("review", "Review the changes", "skill", "$"),
    Command("compact", "Compact, as the conversation lists it", "skill"),
    Command("two words", "Not a word one can type"),
]


async def test_the_api_gives_what_the_harness_tells_each_name_once_per_sign() -> None:
    harness = FakeHarness()
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        harness.session(id).offered = OFFERED
        told = await kernel.call("kernel.sessions.commands", {"id": id})

    assert told["known"] is True
    commands = told["commands"]
    assert [(each["sign"], each["name"]) for each in commands] == [
        ("/", "compact"),
        ("/", "model"),
        ("/", "release-notes"),
        ("/", "acme:deploy"),
        ("$", "review"),
    ]
    assert commands[0] == {
        "name": "compact",
        "description": "Compact, as the conversation lists it",
        "kind": "skill",
        "sign": "/",
        "builtIn": False,
        "plugin": None,
        "menu": False,
    }
    assert (commands[1]["builtIn"], commands[1]["menu"]) == (True, True)
    assert commands[2]["description"] == "Write release notes from the merged pull requests"
    assert commands[3]["plugin"] == "acme"


async def test_nothing_is_listed_while_the_agent_does_not_run() -> None:
    harness = FakeHarness()
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        harness.session(id).offered = OFFERED
        await kernel.call("kernel.sessions.end", {"id": id})
        ended = await kernel.call("kernel.sessions.commands", {"id": id})
        unknown = await refusal(kernel, "kernel.sessions.commands", {"id": "nobody"})

    assert ended == {"commands": [], "known": False}
    assert unknown.code == INVALID_PARAMS


async def test_a_harness_that_fails_or_is_slow_lists_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = FakeHarness()
    monkeypatch.setattr(command_methods, "WAIT", 0.2)
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)

        async def failing() -> Sequence[Command]:
            raise OSError("the transcript went away")

        async def slow() -> Sequence[Command]:
            await anyio.sleep(5)
            return OFFERED

        monkeypatch.setattr(session, "commands", failing)
        failed = await kernel.call("kernel.sessions.commands", {"id": id})
        monkeypatch.setattr(session, "commands", slow)
        with anyio.fail_after(2):
            waited = await kernel.call("kernel.sessions.commands", {"id": id})

    assert failed == {"commands": [], "known": False}
    assert waited == {"commands": [], "known": False}

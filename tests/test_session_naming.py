"""A session Qoqpit numbered is named once from its first exchange by its harness's
smallest model; a name the person gave is kept."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_questions import INSTRUCTIONS, QUESTION
from qoqpit.kernel.places import CommandResult
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from qoqpit.testing.harness_questions import FAKE_ONE_SHOT, AnsweringPlace, answered
from tests.chats import usage
from tests.sessions import IN_A_TERMINAL, create, running

pytestmark = pytest.mark.anyio

AUTO_NAME = "kernel.sessions.autoName"
ASKED = "Fix the login flow, please."
ANSWER = "The login flow works again."


def harness() -> FakeHarness:
    return FakeHarness(capabilities=replace(IN_A_TERMINAL, one_shot=FAKE_ONE_SHOT))


def place(output: bytes = answered("Login flow"), status: int = 0, delay: float = 0) -> Any:
    result = CommandResult(status, output, b"refused\n" if status else b"", timed_out=False)
    return AnsweringPlace(FAKE_ONE_SHOT, result, delay)


async def get(kernel: Kernel, id: str) -> dict[str, Any]:
    session: dict[str, Any] = await kernel.call("kernel.sessions.get", {"id": id})
    return session


def exchange(agent: FakeHarness, id: str, text: str = ASKED) -> None:
    agent.session(id).play(Takes(text), Says(ANSWER, usage(f"r-{text}")), Finishes())


async def asked(kernel: Kernel, id: str, answering: AnsweringPlace, count: int) -> dict[str, Any]:
    """The session once its harness was asked `count` questions and every answer was taken."""
    with anyio.fail_after(5):
        while len(answering.asked) < count:  # noqa: ASYNC110 - the place is polled
            await anyio.sleep(0.01)
        await anyio.sleep(0.05)
        await anyio.wait_all_tasks_blocked()
    return await get(kernel, id)


async def test_a_numbered_session_is_named_once_from_its_first_exchange(
    caplog: pytest.LogCaptureFixture,
) -> None:
    agent, answering = harness(), place()
    async with running(None, agent, answering) as kernel:
        other = await create(kernel, name="Release planning")
        session = await create(kernel)
        exchange(agent, session["id"])
        named = await asked(kernel, session["id"], answering, 1)
        exchange(agent, session["id"], "Now the logout.")
        again = await asked(kernel, session["id"], answering, 1)
        exchange(agent, other["id"])
        await anyio.wait_all_tasks_blocked()

    assert (session["name"], session["namedBy"]) == ("Fake 1", "qoqpit")
    assert (named["name"], named["namedBy"]) == ("Login flow", "conversation")
    assert again["name"] == "Login flow"
    [question] = answering.asked
    assert b"three words" in question[INSTRUCTIONS]
    text = question[QUESTION].decode()
    assert "FOLDER\n/work" in text
    assert "NAMES ALREADY TAKEN\nRelease planning\n" in text
    assert f"FIRST MESSAGE\n{ASKED}" in text
    assert text.endswith(f"THE AGENT'S FIRST ANSWER\n{ANSWER}")
    logged = [r.getMessage() for r in caplog.records if r.name == "qoqpit.kernel.session_naming"]
    assert logged == [
        (
            f"session {session['id']} was asked for a name: fake-small, 50 fresh input, "
            "0 cache write, 0 cache read and 3 output tokens, $0.000100"
        )
    ]


async def test_a_name_the_person_gave_is_kept() -> None:
    agent, answering = harness(), place()
    async with running(None, agent, answering) as kernel:
        given = await create(kernel, name="Mine")
        renamed = await create(kernel)
        await kernel.call("kernel.sessions.rename", {"id": renamed["id"], "name": "Ours"})
        slow = await create(kernel)
        answering.delay = 0.3
        exchange(agent, given["id"])
        exchange(agent, renamed["id"])
        exchange(agent, slow["id"])
        with anyio.fail_after(5):
            while not answering.asked:  # noqa: ASYNC110 - the place is polled
                await anyio.sleep(0.01)
        await kernel.call("kernel.sessions.rename", {"id": slow["id"], "name": "Theirs"})
        await asked(kernel, slow["id"], answering, 1)
        await anyio.sleep(0.4)
        shown = [await get(kernel, s["id"]) for s in (given, renamed, slow)]

    assert len(answering.asked) == 1
    assert [(s["name"], s["namedBy"]) for s in shown] == [
        ("Mine", "person"),
        ("Ours", "person"),
        ("Theirs", "person"),
    ]


async def test_with_the_setting_off_no_session_is_named() -> None:
    agent, answering = harness(), place()
    async with running(None, agent, answering) as kernel:
        await kernel.call("kernel.settings.set", {"key": AUTO_NAME, "value": False})
        session = await create(kernel)
        exchange(agent, session["id"])
        await anyio.sleep(0.1)
        await anyio.wait_all_tasks_blocked()
        shown = await get(kernel, session["id"])

    assert answering.asked == []
    assert shown["name"] == "Fake 1"


@pytest.mark.parametrize(
    ("output", "name"),
    [
        pytest.param(answered("Login flow for the admin screen"), "Login flow for", id="long"),
        pytest.param(
            answered('"Internationalisation-and Localisation"'),
            "Internationalisation-and",
            id="too-long",
        ),
        pytest.param(answered("Login flow\n\nIt is about the login."), "Login flow", id="lines"),
        pytest.param(answered("Logowanie: formularz."), "Logowanie formularz", id="marks"),
        pytest.param(answered('  "" '), "Fake 1", id="empty"),
        pytest.param(answered("Release planning"), "Fake 1", id="taken"),
        pytest.param(b"no answer", "Fake 1", id="unreadable"),
    ],
)
async def test_an_answer_is_cut_to_a_short_name_or_ignored(output: bytes, name: str) -> None:
    agent, answering = harness(), place(output)
    async with running(None, agent, answering) as kernel:
        await create(kernel, name="Release planning")
        session = await create(kernel)
        exchange(agent, session["id"])
        shown = await asked(kernel, session["id"], answering, 1)

    assert shown["name"] == name


@pytest.mark.parametrize(
    "answering",
    [
        pytest.param(place(status=1), id="failed"),
        pytest.param(place(delay=FAKE_ONE_SHOT.time_limit + 1), id="slow"),
    ],
)
async def test_a_session_whose_naming_failed_keeps_its_name_and_is_not_asked_again(
    answering: AnsweringPlace, tmp_path: Path
) -> None:
    agent = harness()
    async with running(tmp_path, agent, answering) as kernel:
        session = await create(kernel)
        exchange(agent, session["id"])
        with anyio.fail_after(5):
            while not answering.asked:  # noqa: ASYNC110 - the place is polled
                await anyio.sleep(0.01)
        await anyio.sleep(FAKE_ONE_SHOT.time_limit if answering.delay else 0.1)
        await asked(kernel, session["id"], answering, 1)
    await answering.end(session["terminal"])

    async with running(tmp_path, agent, answering) as kernel:
        with anyio.fail_after(5):
            while (await get(kernel, session["id"]))["state"] != "idle":  # noqa: ASYNC110 - the API is polled
                await anyio.sleep(0.02)
        exchange(agent, session["id"], "Now the logout.")
        await anyio.sleep(0.1)
        shown = await asked(kernel, session["id"], answering, 1)

    assert len(answering.asked) == 1
    assert (shown["name"], shown["namedBy"]) == ("Fake 1", "qoqpit")

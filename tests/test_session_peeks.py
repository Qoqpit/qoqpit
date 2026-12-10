"""A session's peek (`kernel.sessions.peek`): its state and, while it waits, what it waits on,
and two lines its harness's smallest model writes only when asked, About once per
conversation and Latest again only after the conversation grew, or why they never are."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_questions import QUESTION
from qoqpit.kernel.harnesses import HARNESSES, AgentState
from qoqpit.kernel.model_sources import MODEL_SOURCES
from qoqpit.kernel.places import PLACES, CommandResult
from qoqpit.kernel.questions import Question, choice
from qoqpit.kernel.session_records import now
from qoqpit.testing.fake_harness import (
    CAPABILITIES,
    Asks,
    AsksPermission,
    FakeHarness,
    Finishes,
    Says,
    Takes,
    TurnStep,
)
from qoqpit.testing.harness_questions import FAKE_ONE_SHOT, AnsweringPlace, answered
from qoqpit.testing.model_sources import FakeModelSource
from tests.chats import chat, usage
from tests.codex import codex
from tests.codex_stand_in_exec import events
from tests.codex_stand_in_exec import lines as codex_answer
from tests.sessions import create, running

pytestmark = pytest.mark.anyio

LINES = "About: Fixing the login flow\nLatest: The fix waits for a review."
PERMISSION = Question(
    "permission",
    "Run the tests against a database?",
    ("The suite needs one.",),
    "make test-db",
    (choice("Yes"), choice("Yes, and do not ask again", "for this project"), choice("No")),
)


def harness(*, one_shot: bool = True) -> FakeHarness:
    return FakeHarness(
        capabilities=replace(CAPABILITIES, one_shot=FAKE_ONE_SHOT if one_shot else None)
    )


def place(output: bytes = answered(LINES), status: int = 0, delay: float = 0) -> AnsweringPlace:
    result = CommandResult(status, output, b"refused\n" if status else b"", timed_out=False)
    return AnsweringPlace(FAKE_ONE_SHOT, result, delay)


def last_words(steps: tuple[TurnStep, ...]) -> str:
    for step in reversed(steps):
        if isinstance(step, Says | Asks):
            return step.text
        if isinstance(step, AsksPermission):
            return step.input
    raise ValueError("the steps say nothing")


async def played(kernel: Kernel, agent: FakeHarness, id: str, *steps: TurnStep) -> None:
    """Play `steps` and wait until the chat holds the last words they say."""
    agent.session(id).play(*steps)
    said = last_words(steps)
    with anyio.fail_after(5):
        while not any(said in e["text"] for e in (await chat(kernel, id))["events"]):  # noqa: ASYNC110 - the chat is polled
            await anyio.sleep(0.02)
    await anyio.wait_all_tasks_blocked()


def exchange(text: str, answer: str) -> tuple[TurnStep, ...]:
    return Takes(text), Says(answer, usage(f"r-{text}")), Finishes()


async def peek(kernel: Kernel, id: str) -> dict[str, Any]:
    shown: dict[str, Any] = await kernel.call("kernel.sessions.peek", {"id": id})
    return shown


async def test_about_is_asked_once_and_latest_again_only_after_the_conversation_grows(
    tmp_path: Path,
) -> None:
    agent, answering = harness(), place()
    async with running(tmp_path, agent, answering) as kernel:
        id = (await create(kernel, name="Login"))["id"]
        await played(kernel, agent, id, *exchange("Fix the login flow.", "Fixed it."))
        first = await peek(kernel, id)
        again = await peek(kernel, id)
        answering.result = CommandResult(
            0, answered("About: Something else\nLatest: Merged"), b"", timed_out=False
        )
        await played(kernel, agent, id, *exchange("Merge it.", "Merged."))
        grown = await peek(kernel, id)

    assert (first["name"], first["state"], first["question"], first["error"]) == (
        "Login",
        "idle",
        None,
        None,
    )
    assert (first["about"], first["thread"]) == (
        "Fixing the login flow",
        "The fix waits for a review",
    )
    assert {**again, "active": None} == {**first, "active": None}
    assert (grown["about"], grown["thread"]) == ("Fixing the login flow", "Merged")
    assert len(answering.asked) == 2
    beginning, latest = (asked[QUESTION].decode() for asked in answering.asked)
    assert beginning.startswith("BEGINNING:\nPERSON: Fix the login flow.\nAGENT: Fixed it.\n")
    assert latest.startswith(
        "ABOUT (already written, keep it):\nFixing the login flow\n\nLATEST:\n"
    )
    assert latest.endswith("PERSON: Merge it.\nAGENT: Merged.\n")
    kept = json.loads((tmp_path / "sessions.json").read_text())["sessions"][0]["peek"]
    assert (kept["about"], kept["thread"]) == ("Fixing the login flow", "Merged")


async def test_a_second_peek_waits_for_the_lines_being_written() -> None:
    agent, answering = harness(), place(delay=0.3)
    async with running(None, agent, answering) as kernel:
        id = (await create(kernel, name="Login"))["id"]
        await played(kernel, agent, id, *exchange("Fix the login flow.", "Fixed it."))
        shown: list[dict[str, Any]] = []

        async def read() -> None:
            shown.append(await peek(kernel, id))

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(read)
            tasks.start_soon(read)

    assert len(answering.asked) == 1
    assert [s["thread"] for s in shown] == ["The fix waits for a review"] * 2


async def test_a_waiting_session_shows_what_it_waits_on_word_for_word() -> None:
    agent, answering = harness(), place()
    async with running(None, agent, answering) as kernel:
        asking = (await create(kernel, name="Asking"))["id"]
        choosing = (await create(kernel, name="Choosing"))["id"]
        allowing = (await create(kernel, name="Allowing"))["id"]
        working = (await create(kernel, name="Working"))["id"]
        question = Asks("Should I also fix the logout?\nIt has the same bug.", usage("r-ask"))
        await played(kernel, agent, asking, Takes("Fix the login."), question, Finishes())
        await played(kernel, agent, choosing, *exchange("Add tests.", "Which database?"))
        live = kernel.sessions.live[choosing]
        live.state = AgentState("waiting", now(), "permission", question=PERMISSION)
        said = Says("I will remove the build folder.", usage("r-say"))
        allow = AsksPermission("Bash", '{"command": "rm -rf build"}', "c-1", usage("r-allow"))
        await played(kernel, agent, allowing, Takes("Clean up."), said, allow)
        await played(
            kernel, agent, working, Takes("Go on."), Says("Reading the code.", usage("r-go"))
        )
        shown = {id: await peek(kernel, id) for id in (asking, choosing, allowing, working)}
        card = (await kernel.call("kernel.sessions.get", {"id": choosing}))["question"]

    assert [(s["state"], s["waitingFor"], s["question"]) for s in shown.values()] == [
        ("waiting", "question", "Should I also fix the logout?\nIt has the same bug."),
        (
            "waiting",
            "permission",
            (
                "Run the tests against a database?\nThe suite needs one.\nmake test-db\n"
                "- Yes\n- Yes, and do not ask again: for this project\n- No"
            ),
        ),
        ("waiting", "permission", "I will remove the build folder."),
        ("working", None, None),
    ]
    assert card["title"] == "Run the tests against a database?"


async def test_a_failure_leaves_what_was_written_with_the_reason_and_is_asked_again() -> None:
    agent, answering = harness(), place()
    async with running(None, agent, answering) as kernel:
        id = (await create(kernel, name="Login"))["id"]
        await played(kernel, agent, id, *exchange("Fix the login flow.", "Fixed it."))
        await peek(kernel, id)
        answering.result = CommandResult(1, b"", b"refused\n", timed_out=False)
        await played(kernel, agent, id, *exchange("Merge it.", "Merged."))
        failed = await peek(kernel, id)
        answering.result = CommandResult(0, answered("Nothing to say"), b"", timed_out=False)
        unread = await peek(kernel, id)

    assert (failed["about"], failed["thread"], failed["error"]) == (
        "Fixing the login flow",
        "The fix waits for a review",
        "refused",
    )
    assert (unread["thread"], unread["error"]) == (
        "The fix waits for a review",
        "the model's answer could not be read",
    )
    assert len(answering.asked) == 3


async def test_a_codex_session_is_given_its_lines_by_codexs_smallest_model() -> None:
    one_shot = codex().capabilities.one_shot
    assert one_shot is not None
    agent = FakeHarness(capabilities=replace(CAPABILITIES, one_shot=one_shot))
    output = codex_answer(events(LINES)).encode()
    answering = AnsweringPlace(one_shot, CommandResult(0, output, b"", timed_out=False))
    async with running(None, agent, answering) as kernel:
        id = (await create(kernel, name="Login"))["id"]
        await played(kernel, agent, id, *exchange("Fix the login flow.", "Fixed it."))
        shown = await peek(kernel, id)

    assert (shown["about"], shown["thread"], shown["error"], shown["unasked"]) == (
        "Fixing the login flow",
        "The fix waits for a review",
        None,
        None,
    )
    assert answering.asked[0][QUESTION].decode().startswith("BEGINNING:\nPERSON: Fix the login")


async def test_a_session_whose_harness_is_never_asked_says_why() -> None:
    answering, other, sourced = place(), place(), place()
    async with running(None, harness(), answering) as kernel:
        quiet = await peek(kernel, (await create(kernel, name="Quiet"))["id"])
    plain = harness(one_shot=False)
    async with running(None, plain, other) as kernel:
        id = (await create(kernel, name="Plain"))["id"]
        await played(kernel, plain, id, *exchange("Fix the login flow.", "Fixed it."))
        unasked = await peek(kernel, id)
    agent, kernel = harness(), Kernel()
    kernel.contributions.add(HARNESSES, "test", agent)
    kernel.contributions.add(PLACES, "test", sourced)
    kernel.contributions.add(MODEL_SOURCES, "test", FakeModelSource())
    async with kernel.running():
        gateway = {"name": "Gateway", "source": "fake-source", "model": "gateway-small"}
        id = (await create(kernel, **gateway))["id"]
        await played(kernel, agent, id, *exchange("Fix the login flow.", "Fixed it."))
        elsewhere = await peek(kernel, id)

    assert answering.asked == other.asked == sourced.asked == []
    assert (quiet["about"], quiet["thread"], quiet["error"], quiet["unasked"]) == (None,) * 4
    for shown in (unasked, elsewhere):
        assert (shown["about"], shown["thread"], shown["error"]) == (None, None, None)
    assert [shown["unasked"] for shown in (unasked, elsewhere)] == [
        "Fake cannot be asked for one",
        "it runs on another model source",
    ]

"""The answer length of typed messages: the lengths and their notes, a session's own choice
kept through a restart and published to every client, the default for the others, and a
message asking for a length giving the agent its note once, never with a command and never
shown as the person's words, live or after a restart."""

from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.answer_lengths import NOTE, RULES, asked, note
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.sessions import CHANGED
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat, texts, usage
from tests.messages import key, message, place
from tests.sessions import create, received, refusal, running

pytestmark = pytest.mark.anyio

ASKED = "Why does the build fail?"
SHORT = NOTE.format(label="Short", limit=800)


def test_the_tag_is_short_and_an_older_long_note_is_still_known() -> None:
    assert len(SHORT) < 120 < len(RULES)
    assert asked(SHORT) == "short"
    old = "[Answer length: Short (800 characters). Qoqpit added this note; the person did not"
    assert asked(old) == "short"


SETTING = "kernel.sessions.answerLength"


async def send(kernel: Kernel, id: str, text: str, **params: Any) -> dict[str, Any]:
    sent: dict[str, Any] = await kernel.call(
        "kernel.sessions.send", {"id": id, "text": text, **params}
    )
    await anyio.wait_all_tasks_blocked()
    return sent


async def test_the_lengths_are_listed_with_their_notes_and_the_default_follows_settings() -> None:
    kernel = Kernel()
    listed = await kernel.call("kernel.answerLengths.list")
    await kernel.call("kernel.settings.set", {"key": SETTING, "value": "short"})
    changed = await kernel.call("kernel.answerLengths.list")
    setting = await kernel.call("kernel.settings.get", {"key": SETTING})

    shown = [(o["id"], o["label"], o["about"], o["limit"]) for o in listed["options"]]
    assert shown == [
        ("regular", "Regular", "As long as the agent finds useful", None),
        ("medium", "Medium", "Up to 1,500 characters", 1500),
        ("short", "Short", "Up to 800 characters", 800),
        ("veryShort", "Very short", "Up to 500 characters", 500),
    ]
    notes = [o["note"] for o in listed["options"]]
    assert notes == [None, note("medium"), SHORT, note("veryShort")]
    assert "max 500 characters" in str(note("veryShort"))
    assert (listed["default"], changed["default"]) == ("veryShort", "short")
    assert setting["choiceLabels"] == [
        "Regular",
        "Medium · up to 1,500 characters",
        "Short · up to 800 characters",
        "Very short · up to 500 characters",
    ]
    assert [asked(o["note"]) for o in listed["options"]] == [None, "medium", "short", "veryShort"]
    refused = await refusal(kernel, "kernel.settings.set", {"key": SETTING, "value": "long"})
    assert refused.code == INVALID_PARAMS


async def test_a_session_keeps_its_own_length_through_a_restart_and_every_client_hears_it(
    tmp_path: Path,
) -> None:
    connection = Connection()
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        session = await create(kernel)
        id = session["id"]
        kernel.events.subscribe(connection, [CHANGED], None)
        chosen = await kernel.call("kernel.sessions.setAnswerLength", {"id": id, "length": "short"})
        heard = [e["payload"] for e in received(connection) if e["payload"]["id"] == id]
        other = await create(kernel)

    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        again = await kernel.call("kernel.sessions.get", {"id": id})
        followed = await kernel.call("kernel.sessions.setAnswerLength", {"id": id, "length": None})
        unknown = await refusal(
            kernel, "kernel.sessions.setAnswerLength", {"id": id, "length": "long"}
        )

    assert "answerLength" not in session
    assert "answerLength" not in other
    assert chosen["answerLength"] == again["answerLength"] == "short"
    assert heard[-1] == chosen
    assert "answerLength" not in followed
    assert unknown.code == INVALID_PARAMS


async def test_the_agent_gets_the_note_once_and_the_chat_shows_the_words_with_the_length(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = await create(kernel)
        id = session["id"]
        agent = harness.session(id)
        agent.play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()
        sent = await send(kernel, id, ASKED, answerLength="short")
        waiting = (await chat(kernel, id))["waiting"]
        given = f"{ASKED}\n\n{SHORT}"
        agent.play(Finishes(), Takes(given), Says("A missing key.", usage("r1")), Finishes())
        await anyio.wait_all_tasks_blocked()
        live = await chat(kernel, id)

    async with running(tmp_path, harness, FakePlace()) as kernel:
        again = await chat(kernel, id)

    assert agent.received == [given]
    assert sent["event"]["text"] == ASKED
    assert [(e["text"], e.get("answerLength")) for e in waiting] == [(ASKED, "short")]
    assert texts(live["events"]) == ["Start.", ASKED, "A missing key."]
    assert [e.get("answerLength") for e in live["events"]] == [None, "short", None]
    assert again == live


@pytest.mark.parametrize(
    ("text", "length"),
    [
        ("/compact", "short"),
        ("  !git status", "veryShort"),
        (ASKED, "regular"),
    ],
    ids=["command", "shell-line", "regular"],
)
async def test_a_command_or_a_regular_length_goes_as_it_was_typed(text: str, length: str) -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        sent = await send(kernel, session["id"], text, answerLength=length)

    assert harness.session(session["id"]).received == [text]
    assert "answerLength" not in sent["event"]


async def test_an_instruction_and_a_length_together_are_refused() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        params = {"id": session["id"], "text": ASKED, "instruction": "[Answer briefly.]"}
        refused = await refusal(kernel, "kernel.sessions.send", params | {"answerLength": "short"})
        await send(kernel, **params, answerLength="regular")

    assert refused.code == INVALID_PARAMS
    assert harness.session(session["id"]).received == [f"{ASKED}\n\n[Answer briefly.]"]


async def test_another_session_s_agent_sends_without_the_session_s_length() -> None:
    harness, local = FakeHarness(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local", name="Planner")
        worker = await create(kernel, place="local", name="Worker")
        chosen = {"id": worker["id"], "length": "short"}
        await kernel.call("kernel.sessions.setAnswerLength", chosen)
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Go.")
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, worker["id"])

    (given,) = harness.session(worker["id"]).received
    assert "[Answer length:" not in given
    assert all("answerLength" not in event for event in [*page["events"], *page["waiting"]])

"""A session's conversation through the API: read in parts, followed, given messages."""

from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.api.schema import openrpc
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, RpcError
from qoqpit.kernel.chat_records import PERSON
from qoqpit.kernel.chats import CHAT_CHANGED
from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import (
    Calls,
    Ends,
    FakeHarness,
    Finishes,
    Interrupted,
    Returns,
    Says,
    Takes,
)
from qoqpit.testing.places import FakePlace
from tests.chats import changes, chat, send, subscribed, texts, usage
from tests.sessions import create, refusal, running

pytestmark = pytest.mark.anyio


async def test_a_long_conversation_is_read_latest_first_then_older_without_a_gap() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        steps = [Says(f"Line {n}.", usage(f"r{n}")) for n in range(1, 121)]
        harness.session(session["id"]).play(Takes("Count."), *steps, Finishes())
        await anyio.wait_all_tasks_blocked()

        latest = await chat(kernel, session["id"], limit=50)
        older = await chat(kernel, session["id"], limit=50, before=latest["events"][0]["id"])
        oldest = await chat(kernel, session["id"], limit=50, before=older["events"][0]["id"])
        error = await refusal(
            kernel, "kernel.sessions.chat", {"id": session["id"], "before": "no-such-event"}
        )

    read = oldest["events"] + older["events"] + latest["events"]
    assert texts(read) == ["Count.", *[f"Line {n}." for n in range(1, 121)]]
    assert len({event["id"] for event in read}) == len(read)
    assert [latest["more"], older["more"], oldest["more"]] == [True, True, False]
    assert len(oldest["events"]) == 21
    assert error.code == INVALID_PARAMS


async def test_a_subscriber_gets_a_reply_in_order_and_a_tool_call_with_its_result() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        connection = subscribed(kernel)
        harness.session(session["id"]).play(
            Takes("Run the tests."),
            Says("Running them.", usage("r1")),
            Calls("bash", '{"command": "pytest"}', "c1", usage("r1")),
        )
        await anyio.wait_all_tasks_blocked()
        harness.session(session["id"]).play(Returns("c1", "3 passed"), Finishes())
        await anyio.wait_all_tasks_blocked()

        page = await chat(kernel, session["id"])

    shown = [(c["event"]["kind"], c["event"]["sender"]["kind"]) for c in changes(connection)]
    assert shown == [
        ("message", "person"),
        ("message", "agent"),
        ("tool", "agent"),
        ("tool", "agent"),
    ]
    tool = page["events"][-1]
    assert (tool["tool"], tool["text"], tool["result"]) == (
        "bash",
        '{"command": "pytest"}',
        "3 passed",
    )
    assert len(page["events"]) == 3


async def test_a_message_to_an_idle_agent_is_delivered_and_shown_once() -> None:
    harness = FakeHarness(answer=lambda text: [Says(f"Done: {text}", usage("r1")), Finishes()])
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        connection = subscribed(kernel)

        sent = await send(kernel, session["id"], "Fix the test.")
        page = await chat(kernel, session["id"])

    assert sent["delivery"] == "delivered"
    assert (sent["event"]["waiting"], sent["event"]["text"]) == (True, "Fix the test.")
    assert texts(page["events"]) == ["Fix the test.", "Done: Fix the test."]
    assert page["waiting"] == []
    waiting, taken, _ = changes(connection)
    assert waiting["event"]["waiting"]
    assert (taken["replaces"], taken["event"]["waiting"]) == (sent["event"]["id"], False)


async def test_a_message_to_a_working_agent_waits_until_the_agent_takes_it() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Fix the test."), Says("Looking.", usage("r1")))
        await anyio.wait_all_tasks_blocked()

        sent = await send(kernel, session["id"], "Lint it too.")
        while_working = await chat(kernel, session["id"])
        agent.play(Says("Fixed.", usage("r1")), Finishes(), Takes("Lint it too."))
        await anyio.wait_all_tasks_blocked()
        after = await chat(kernel, session["id"])

    assert sent["delivery"] == "queued"
    assert texts(while_working["events"]) == ["Fix the test.", "Looking."]
    assert texts(while_working["waiting"]) == ["Lint it too."]
    assert texts(after["events"]) == ["Fix the test.", "Looking.", "Fixed.", "Lint it too."]
    assert not any(event["waiting"] for event in after["events"])
    assert after["waiting"] == []


async def test_a_message_from_another_session_is_shown_as_from_that_session() -> None:
    harness = FakeHarness(answer=lambda _: [Finishes()])
    async with running(None, harness, FakePlace()) as kernel:
        session, other = await create(kernel), await create(kernel)

        await send(kernel, session["id"], "Please review.", from_session=other["id"])
        await kernel.call(
            "kernel.sessions.send",
            {"id": session["id"], "text": "Hi.", "fromSession": other["id"]},
        )
        await anyio.wait_all_tasks_blocked()
        relayed, person = (await chat(kernel, session["id"]))["events"]

    assert relayed["sender"] == {"kind": "session", "session": other["id"]}
    assert person["sender"] == {"kind": "person", "session": None}


async def test_identical_messages_from_two_senders_keep_their_senders_in_order() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session, other = await create(kernel), await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()

        await send(kernel, session["id"], "Yes.", from_session=other["id"])
        await send(kernel, session["id"], "Yes.")
        agent.play(Finishes(), Takes("Yes."), Says("One.", usage("r1")), Takes("Yes."))
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])

    senders = [(e["text"], e["sender"]["kind"], e["uncertain"]) for e in page["events"]]
    assert senders == [
        ("Start.", "person", False),
        ("Yes.", "session", False),
        ("One.", "agent", False),
        ("Yes.", "person", False),
    ]


async def test_line_endings_preserve_sender_order_and_spaces_still_distinguish_messages() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session, other = await create(kernel), await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()

        lf, crlf = "Check scope\nSave  result.", "Check scope\r\nSave  result."
        first = await send(kernel, session["id"], crlf, from_session=other["id"])
        second = await send(kernel, session["id"], lf)
        distinct = await send(
            kernel, session["id"], "Check scope\r\nSave result.", from_session=other["id"]
        )
        assert (await chat(kernel, session["id"]))["waiting"] == [
            first["event"],
            second["event"],
            distinct["event"],
        ]
        connection = subscribed(kernel)

        agent.play(Finishes(), Takes(lf))
        await anyio.wait_all_tasks_blocked()
        confirmed = await chat(kernel, session["id"])
        agent.play(Takes(crlf), Takes(lf))
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])

    sender = {"kind": "session", "session": other["id"]}
    assert confirmed["events"][-1]["sender"] == sender
    assert confirmed["events"][-1]["uncertain"] is False
    assert confirmed["waiting"] == [second["event"], distinct["event"]]
    assert page["waiting"] == [distinct["event"]]
    assert [
        (event["text"], event["sender"], event["uncertain"]) for event in page["events"][1:]
    ] == [
        (lf, sender, True),
        (crlf, {"kind": "person", "session": None}, True),
        (lf, {"kind": "person", "session": None}, True),
    ]
    received = changes(connection)
    assert [change["replaces"] for change in received if change["replaces"] is not None] == [
        first["event"]["id"],
        second["event"]["id"],
    ]
    assert received[-1]["replaces"] is None


async def test_a_message_typed_into_the_terminal_next_to_its_twin_is_marked_uncertain() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session, other = await create(kernel), await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()
        connection = subscribed(kernel)

        await send(kernel, session["id"], "Yes.", from_session=other["id"])
        agent.play(Finishes(), Takes("Yes."), Takes("Yes."))
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])

    twins = [(e["sender"]["kind"], e["uncertain"]) for e in page["events"][1:]]
    assert twins == [("session", True), ("person", True)]
    updated = [c["event"]["id"] for c in changes(connection) if c["event"]["uncertain"]]
    assert updated == [page["events"][1]["id"], page["events"][2]["id"]]


async def test_stopping_a_turn_leaves_the_agent_idle_and_notes_it_once() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Fix it."), Says("Looking.", usage("r1")))
        await anyio.wait_all_tasks_blocked()
        await send(kernel, session["id"], "And lint.")

        stopped = await kernel.call("kernel.sessions.stop", {"id": session["id"]})
        agent.play(Interrupted())
        await anyio.wait_all_tasks_blocked()
        again = await kernel.call("kernel.sessions.stop", {"id": session["id"]})
        after = await kernel.call("kernel.sessions.get", {"id": session["id"]})
        page = await chat(kernel, session["id"])

    assert agent.stops == 1
    assert stopped["id"] == again["id"]
    assert after["state"] == "idle"
    kinds = [(e["kind"], e["text"]) for e in page["events"]]
    assert kinds == [
        ("message", "Fix it."),
        ("message", "Looking."),
        ("notice", "The turn was stopped."),
    ]
    assert page["events"][-1]["sender"] == {"kind": "kernel", "session": None}
    assert texts(page["waiting"]) == ["And lint."]


async def test_a_stopped_agent_keeps_a_message_it_accepted_into_its_native_queue() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Fix it."))
        await anyio.wait_all_tasks_blocked()
        sent = await send(kernel, session["id"], "Also this.")
        connection = subscribed(kernel)

        agent.play(Ends())
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])
        stopped = await refusal(kernel, "kernel.sessions.stop", {"id": session["id"]})
        not_sent = await refusal(
            kernel, "kernel.sessions.send", {"id": session["id"], "text": "Hello?"}
        )

    gone = [(c["event"]["text"], c["gone"]) for c in changes(connection)]
    assert gone == []
    assert page["waiting"] == [sent["event"]]
    assert stopped.data["reason"] == not_sent.data["reason"] == "the session's agent is not running"


async def test_a_message_the_harness_refuses_is_gone_and_the_send_refused() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Ends())
        connection = subscribed(kernel)
        live = kernel.sessions.live[session["id"]]

        with pytest.raises(RpcError) as raised:
            await kernel.sessions.chats.send(session["id"], live.session, "Hi.", PERSON)
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])

    assert raised.value.code == REFUSED
    assert raised.value.data["reason"].startswith("the agent took no message")
    assert [(c["event"]["text"], c["gone"]) for c in changes(connection)] == [
        ("Hi.", False),
        ("Hi.", True),
    ]
    assert page["waiting"] == []


async def test_a_resumed_session_notes_it_and_keeps_its_conversation() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Takes("Fix it."), Says("Done.", usage("r1")), Ends())
        await anyio.wait_all_tasks_blocked()

        await kernel.call("kernel.sessions.resume", {"id": session["id"]})
        harness.session(session["id"]).play(Takes("More."))
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])

    assert texts(page["events"]) == [
        "Fix it.",
        "Done.",
        "The agent was started again in this conversation.",
        "More.",
    ]


async def test_the_chat_method_and_its_event_are_in_the_schema() -> None:
    kernel = Kernel()
    schema = openrpc(kernel.table)

    methods = {method["name"] for method in schema["methods"]}
    topics = {topic["name"] for topic in schema["x-events"]["topics"]}
    assert {"kernel.sessions.chat", "kernel.sessions.send", "kernel.sessions.stop"} <= methods
    assert CHAT_CHANGED in topics


async def test_messages_that_a_typed_twin_makes_indistinguishable_are_all_uncertain(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session, other = await create(kernel), await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()
        for _ in range(2):
            await send(kernel, session["id"], "Same.", from_session=other["id"])
        connection = subscribed(kernel)

        agent.play(Finishes(), Takes("Same."), Takes("Same."), Takes("Same."))
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])

    async with running(tmp_path, harness, FakePlace()) as kernel:
        again = await chat(kernel, session["id"])

    same = page["events"][1:]
    assert [(e["sender"]["kind"], e["uncertain"]) for e in same] == [
        ("session", True),
        ("session", True),
        ("person", True),
    ]
    published = [(c["event"]["id"], c["event"]["uncertain"]) for c in changes(connection)]
    first, second, third = (e["id"] for e in same)
    assert published == [
        (first, False),
        (second, False),
        (first, True),
        (second, True),
        (third, True),
    ]
    assert again == page

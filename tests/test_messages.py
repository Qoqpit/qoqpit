"""Messages between agents through the API: sent as the session the key names,
delivered once into the recipient's conversation, replied to and marked read."""

import anyio
import pytest

from qoqpit.kernel.api.schema import openrpc
from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.chat_records import PERSON, Sender, Sent
from qoqpit.kernel.chats import Outgoing
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE
from qoqpit.kernel.places import PLACES, InputUncertainError
from qoqpit.testing.fake_harness import Ends, FakeHarness, Finishes, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat, texts
from tests.messages import answering, key, listed, message, place, states, watching
from tests.sessions import create, refusal, running
from tests.test_codex_local import chat as wait_for_chat

pytestmark = pytest.mark.anyio


async def test_a_message_to_an_idle_agent_appears_once_in_its_conversation_from_the_sender() -> (
    None
):
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local", name="Planner")
        worker = await create(kernel, place="local", name="Worker")
        connection = watching(kernel)

        sent = await message(
            kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Run the tests."
        )
        page = await chat(kernel, worker["id"])
        (kept,) = await listed(kernel, worker["id"])

    (event,) = page["events"]
    assert event["sender"] == {"kind": "session", "session": planner["id"]}
    head, text = event["text"].split("\n", 1)
    assert text == "Run the tests."
    assert f"Message {sent['id']} from another agent, not the person" in head
    assert f'session "Planner" (session {planner["id"]}; harness Fake;' in head
    assert f"conversation conversation-{planner['id']}" in head
    assert f'"${FOLDER_VARIABLE}/qoqpit-message" reply {sent["id"]}' in head
    assert harness.session(worker["id"]).received == [event["text"]]
    assert sent["state"] == "queued"
    assert (kept["sender"], kept["recipient"], kept["state"]) == (
        planner["id"],
        worker["id"],
        "delivered",
    )
    assert states(connection) == [
        ("Run the tests.", "queued"),
        ("Run the tests.", "offered"),
        ("Run the tests.", "delivered"),
    ]


async def test_a_persons_message_waits_for_an_earlier_saved_agent_offer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        id = (await create(kernel, place="local"))["id"]
        send, offering, release = kernel.sessions.send, anyio.Event(), anyio.Event()

        async def hold_offer(
            id: str, text: str | Outgoing, sender: Sender = PERSON, event: str | None = None
        ) -> Sent:
            if sender.kind == "session":
                offering.set()
                await release.wait()
            return await send(id, text, sender, event)

        monkeypatch.setattr(kernel.sessions, "send", hold_offer)
        await message(kernel, "send", key=key(local, planner["id"]), to=id, text="First offer.")
        try:
            with anyio.fail_after(5):
                await offering.wait()
            sent = await kernel.call("kernel.sessions.send", {"id": id, "text": "Second message."})
            assert sent["delivery"] == "queued"
            assert harness.session(id).received == []
        finally:
            release.set()
        await wait_for_chat(kernel, id, 2, messages_only=True)
        page = await chat(kernel, id)
        assert [event["text"].splitlines()[-1] for event in page["events"]] == [
            "First offer.",
            "Second message.",
        ]
        assert page["waiting"] == []


async def test_a_message_to_a_working_agent_waits_for_it_and_is_delivered_once() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        agent = harness.session(worker["id"])
        agent.play(Takes("Build it."))
        await anyio.wait_all_tasks_blocked()

        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Ping.")
        waiting = await chat(kernel, worker["id"])
        (offered,) = await listed(kernel, worker["id"])
        agent.play(Finishes())
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, worker["id"])
        (delivered,) = await listed(kernel, worker["id"])

    assert texts(waiting["events"]) == ["Build it."]
    assert [w["text"].split("\n")[1] for w in waiting["waiting"]] == ["Ping."]
    assert offered["state"] == "offered"
    assert [e["text"].split("\n")[-1] for e in page["events"]] == ["Build it.", "Ping."]
    assert page["waiting"] == []
    assert delivered["state"] == "delivered"
    assert len(agent.received) == 1
    assert delivered["offers"] == 1


@pytest.mark.parametrize("taken", [False, True])
async def test_an_uncertain_offer_is_never_sent_twice_while_running(
    monkeypatch: pytest.MonkeyPatch, *, taken: bool
) -> None:
    harness, local = answering(), place()
    attempts: list[str] = []

    async def uncertain(text: str) -> str:
        attempts.append(text)
        raise InputUncertainError("tmux did not confirm the input")

    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        id = worker["id"]
        agent = harness.session(id)
        monkeypatch.setattr(agent, "send", uncertain)
        await message(kernel, "send", key=key(local, planner["id"]), to=id, text="Ping.")
        pending = await chat(kernel, id)
        (offer,) = pending["waiting"]
        assert [text.split("\n")[-1] for text in attempts] == ["Ping."]
        if taken:
            agent.play(Takes(offer["text"]))
        else:
            await kernel.sessions.chats.withdraw(id, offer["id"])
        kernel.messages.session_changed(kernel.sessions.info(id))
        await anyio.wait_all_tasks_blocked()
        (kept,) = await listed(kernel, id)
        assert kept["state"] == ("delivered" if taken else "offered")
        assert kept["offers"] == len(attempts) == 1
        assert (await chat(kernel, id))["waiting"] == []


async def test_a_message_to_an_agent_that_is_not_running_is_kept_until_it_runs_again() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        actor = harness.session(worker["id"])
        actor.native_receipts = False
        actor.play(Takes("Work."))
        await anyio.wait_all_tasks_blocked()
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        harness.session(worker["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        (queued,) = await listed(kernel, worker["id"])
        later = await message(
            kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="And this."
        )

        await kernel.call("kernel.sessions.resume", {"id": worker["id"]})
        await anyio.wait_all_tasks_blocked()
        delivered = await listed(kernel, worker["id"])
        page = await chat(kernel, worker["id"])

    assert (queued["state"], queued["offers"]) == ("queued", 1)
    assert later["state"] == "queued"
    assert [(m["state"], m["offers"]) for m in delivered] == [("delivered", 2), ("delivered", 1)]
    taken = [e["text"].split("\n")[-1] for e in page["events"] if e["sender"]["kind"] != "kernel"]
    assert taken == ["Work.", "Hi.", "And this."]


async def test_a_reply_reaches_the_sender_linked_to_the_message_and_reading_sends_nothing() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        asked = await message(
            kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Status?"
        )
        replied = await message(
            kernel, "reply", key=key(local, worker["id"]), to=asked["id"], text="Green."
        )
        heard = list(harness.session(planner["id"]).received)
        told = list(harness.session(worker["id"]).received)
        read = await message(kernel, "read", key=key(local, planner["id"]), id=replied["id"])
        again = await message(kernel, "read", key=key(local, planner["id"]), id=replied["id"])
        inbox = await listed(kernel, planner["id"], inbox=True)
        history = await listed(kernel, planner["id"])

    assert (replied["sender"], replied["recipient"]) == (worker["id"], planner["id"])
    assert replied["replyTo"] == asked["id"]
    (reply,) = heard
    assert f", in reply to {asked['id']}." in reply.split("\n")[0]
    assert reply.endswith("\nGreen.")
    assert harness.session(planner["id"]).received == heard, "reading sends nothing back"
    assert harness.session(worker["id"]).received == told
    assert read["state"] == again["state"] == "read"
    assert read["read"] == again["read"]
    assert inbox == []
    assert [(m["text"], m["state"]) for m in history] == [("Status?", "read"), ("Green.", "read")]


async def test_only_the_recipient_replies_to_a_message_or_marks_it_read() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        third = await create(kernel, place="local")
        asked = await message(
            kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Status?"
        )
        refusals = [
            await refusal(kernel, f"kernel.messages.{method}", params)
            for method, params in (
                ("read", {"key": key(local, planner["id"]), "id": asked["id"]}),
                ("read", {"key": key(local, third["id"]), "id": asked["id"]}),
                ("reply", {"key": key(local, third["id"]), "to": asked["id"], "text": "Me."}),
                ("read", {"key": key(local, worker["id"]), "id": "no-such-message"}),
            )
        ]
        (kept,) = await listed(kernel, worker["id"])

    assert [error.code for error in refusals] == [REFUSED] * 4
    assert [error.data["reason"] for error in refusals] == [
        "only the message's recipient marks it read",
        "only the message's recipient marks it read",
        "only the message's recipient replies to it",
        "there is no message no-such-message",
    ]
    assert kept["state"] == "delivered"


async def test_the_sender_is_the_session_the_key_names_and_no_one_else() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        other = key(local, worker["id"])
        forged = f"{worker['id']}.{'0' * 64}"
        borrowed = key(local, planner["id"]).replace(planner["id"], worker["id"])
        refusals = [
            await refusal(
                kernel, "kernel.messages.send", {"key": given, "to": planner["id"], "text": "Hi."}
            )
            for given in (forged, borrowed, "no-dot", "")
        ]
        named = await kernel.call(
            "kernel.messages.send",
            {"key": other, "to": planner["id"], "text": "Hi.", "sender": planner["id"]},
        )
        sent = await message(kernel, "send", key=other, to=planner["id"], text="From me.")

    assert [error.data for error in refusals] == [
        {"reason": "the message key names no session"}
    ] * 4
    assert all(other not in str(error.data) for error in refusals)
    assert other not in str(named)
    assert named["sender"] == worker["id"]
    assert sent["sender"] == worker["id"]


async def test_a_message_to_an_unknown_or_ended_session_or_from_an_ended_one_is_refused() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local", name="Worker")
        ended = await create(kernel, place="local")
        gone = key(local, ended["id"])
        await kernel.call("kernel.sessions.end", {"id": ended["id"]})
        mine = key(local, planner["id"])
        refusals = [
            await refusal(kernel, "kernel.messages.send", {"key": given, "to": to, "text": "Hi."})
            for given, to in (
                (mine, "no-such-session"),
                (mine, ended["id"]),
                (mine, planner["id"]),
                (gone, worker["id"]),
            )
        ]

    assert [error.data["reason"] for error in refusals] == [
        "there is no session no-such-session",
        f"the session {ended['name']} has ended",
        "a session does not send messages to itself",
        "the sending session has ended",
    ]


async def test_a_message_not_yet_given_is_not_marked_read() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        harness.session(worker["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        sent = await message(
            kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi."
        )
        early = await refusal(
            kernel, "kernel.messages.read", {"key": key(local, worker["id"]), "id": sent["id"]}
        )
        (kept,) = await listed(kernel, worker["id"])

    assert early.data == {
        "reason": "the message is queued, not given to the agent",
        "id": sent["id"],
    }
    assert kept["state"] == "queued"


async def test_a_queued_message_whose_sender_was_removed_is_refused_with_its_reason() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        harness.session(worker["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        await kernel.call("kernel.sessions.end", {"id": planner["id"]})
        await kernel.call("kernel.sessions.remove", {"id": planner["id"]})
        await kernel.call("kernel.sessions.resume", {"id": worker["id"]})
        await anyio.wait_all_tasks_blocked()
        (refused,) = await listed(kernel, worker["id"])

    assert (refused["state"], refused["reason"]) == ("refused", "its sender's session was removed")
    assert harness.session(worker["id"]).received == []


async def test_a_queued_message_is_refused_with_its_reason_once_the_recipient_ends() -> None:
    harness, local = FakeHarness(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        harness.session(worker["id"]).play(Takes("Work."))
        await anyio.wait_all_tasks_blocked()
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        await kernel.call("kernel.sessions.end", {"id": worker["id"]})
        await anyio.wait_all_tasks_blocked()
        (refused,) = await listed(kernel, worker["id"])

    assert refused["state"] == "refused"
    assert refused["reason"] == "the session ended before its agent took it"


async def test_sending_again_with_the_same_id_sends_once_and_another_content_is_refused() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        params = {"key": key(local, planner["id"]), "to": worker["id"], "text": "Once."}
        first = await message(kernel, "send", **params, id="retry-0001")
        again = await message(kernel, "send", **params, id="retry-0001")
        other = await refusal(
            kernel, "kernel.messages.send", {**params, "text": "Twice.", "id": "retry-0001"}
        )
        kept = await listed(kernel, worker["id"])

    assert again["id"] == first["id"] == "retry-0001"
    assert [m["text"] for m in kept] == ["Once."]
    assert len(harness.session(worker["id"]).received) == 1
    assert other.data == {"reason": "the id names another message", "id": "retry-0001"}


async def test_peers_are_the_sessions_not_ended_but_the_one_asking() -> None:
    async with running(None, answering(), place()) as kernel:
        planner = await create(kernel, place="local", name="Planner")
        worker = await create(kernel, place="local", name="Worker")
        ended = await create(kernel, place="local")
        await kernel.call("kernel.sessions.end", {"id": ended["id"]})
        peers = (await message(kernel, "peers", session=planner["id"]))["peers"]
        everyone = (await message(kernel, "peers"))["peers"]

    assert [(p["id"], p["name"], p["state"]) for p in peers] == [(worker["id"], "Worker", "idle")]
    assert [p["name"] for p in everyone] == ["Planner", "Worker"]
    assert peers[0]["canReply"] is True


async def test_a_remote_agent_receives_a_message_with_its_reply_command() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        kernel.contributions.add(PLACES, "test", FakePlace("ssh-test", "Remote through SSH"))
        sender = await create(kernel, place="local", name="Planner")
        worker = await create(kernel, place="ssh-test", name="Remote Worker")

        sent = await message(
            kernel, "send", key=key(local, sender["id"]), to=worker["id"], text="Run the tests."
        )
        (peer,) = (await message(kernel, "peers", session=sender["id"]))["peers"]
        (event,) = (await chat(kernel, worker["id"]))["events"]

    head, body = event["text"].split("\n", 1)
    assert f'"${FOLDER_VARIABLE}/qoqpit-message" reply {sent["id"]}' in head
    assert body == "Run the tests."
    assert event["sender"] == {"kind": "session", "session": sender["id"]}
    assert peer["id"] == worker["id"]
    assert peer["canReply"] is True


async def test_an_agent_started_without_the_command_is_told_it_cannot_reply() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        sender = await create(kernel, place="local", name="Planner")
        worker = await create(kernel, place="local", name="Older Worker")
        record = kernel.sessions.records[worker["id"]]
        assert record.launch is not None
        launch = record.launch.model_copy(update={"environment": {}})
        await kernel.sessions.update(worker["id"], launch=launch)

        await message(
            kernel, "send", key=key(local, sender["id"]), to=worker["id"], text="Run the tests."
        )
        (peer,) = (await message(kernel, "peers", session=sender["id"]))["peers"]
        (event,) = (await chat(kernel, worker["id"]))["events"]

    assert "You cannot reply from this machine." in event["text"].split("\n")[0]
    assert "qoqpit-message" not in event["text"]
    assert peer["canReply"] is False


async def test_a_message_text_is_cleaned_as_a_terminal_gives_it_back_and_searched() -> None:
    harness, local = answering(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        sent = await message(
            kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="a\r\nb\x07\tc"
        )
        found = await listed(kernel, planner["id"], search="B\tC")
        missing = await listed(kernel, planner["id"], search="nothing")

    assert sent["text"] == "a\nb\tc"
    assert [m["id"] for m in found] == [sent["id"]]
    assert missing == []


async def test_the_message_methods_and_event_are_in_the_schema() -> None:
    async with running(None, answering(), place()) as kernel:
        schema = openrpc(kernel.table)

    methods = {method["name"] for method in schema["methods"]}
    assert {f"kernel.messages.{name}" for name in ("send", "reply", "read", "list", "peers")} <= (
        methods
    )
    assert "kernel.messages.changed" in {topic["name"] for topic in schema["x-events"]["topics"]}

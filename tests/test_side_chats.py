"""A side chat: a second conversation beside a session, begun as a copy of its conversation,
told it is a copy, kept out of the list and the agents' messaging, sending back one summary,
and closed with its conversation kept; one that fails leaves no copy in its harness's files."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HarnessError, Running
from qoqpit.kernel.places import Place
from qoqpit.kernel.side_chats import CHANGED as SIDE_CHANGED
from qoqpit.kernel.side_chats import FIRST, SENT_BACK, SUMMARY
from qoqpit.testing.fake_copying import CopyingFakeHarness
from qoqpit.testing.fake_harness import Ends, FakeHarness, FakeSession, Finishes, Says, Step, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat, usage
from tests.messages import key
from tests.sessions import CHANGED, create, listed, received, refusal, running

pytestmark = pytest.mark.anyio

ASKED = "Draft the release notes."
SETTLED = "Lead with the narrower sidebar; keyboard shortcuts go second."


def answer(text: str) -> list[Step]:
    if text.startswith(SUMMARY):
        return [Says(SETTLED, usage("summary")), Finishes()]
    return [Says(f"Echo: {text}", usage(f"r-{text}")), Finishes()]


def place() -> FakePlace:
    return FakePlace("local", "This computer")


async def main_session(kernel: Kernel) -> dict[str, Any]:
    """A session named Release notes with one exchange, as its fake agent played it."""
    session = await create(kernel, place="local", name="Release notes")
    await kernel.call("kernel.sessions.send", {"id": session["id"], "text": ASKED})
    await settled(kernel)
    return session


async def settled(kernel: Kernel) -> None:
    for _ in range(3):
        await anyio.sleep(0.05)
        await anyio.wait_all_tasks_blocked()
    assert kernel


async def side_chats(kernel: Kernel) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call("kernel.sideChats.list")
    return found


def texts(page: dict[str, Any]) -> list[tuple[str, str]]:
    return [(e["sender"]["kind"], e["text"]) for e in page["events"] if e["kind"] == "message"]


async def test_a_side_chat_continues_a_copy_told_what_it_is_and_is_no_session_of_the_list() -> None:
    agent, local = CopyingFakeHarness(answer=answer), place()
    async with running(None, agent, local) as kernel:
        main = await main_session(kernel)
        watched = Connection()
        kernel.events.subscribe(watched, [CHANGED, SIDE_CHANGED], None)
        opened = await kernel.call("kernel.sideChats.open", {"id": main["id"]})
        side = opened["chat"]
        again = await kernel.call("kernel.sideChats.open", {"id": main["id"]})
        await settled(kernel)
        copied = await chat(kernel, side["id"])
        sessions = [session["id"] for session in await listed(kernel)]
        peers = await kernel.call("kernel.messages.peers", {"session": main["id"]})
        groups = await kernel.call("kernel.sessionGroups.list")
        listing = await side_chats(kernel)
        events = received(watched)

    assert opened["session"] == main["id"]
    assert again["chat"]["id"] == side["id"]
    assert (side["harness"], side["place"], side["folder"]) == ("fake", "local", "/work")
    assert side["model"] == main["model"]
    [(request, copy)] = agent.copies
    assert (request.session, request.resume, copy.conversation) == (
        side["id"],
        None,
        main["conversation"],
    )
    assert 'the session "Release notes"' in copy.note
    assert copy.note in agent.launches[side["id"]].environment["FAKE_INSTRUCTIONS"]
    assert side["conversation"] == f"copy-{side['id']}" != main["conversation"]
    assert texts(copied) == [("person", ASKED), ("agent", f"Echo: {ASKED}")]
    assert agent.session(side["id"]).received == []
    assert sessions == [main["id"]]
    assert [peer["id"] for peer in peers["peers"]] == []
    assert side["id"] not in str(groups)
    assert [each["chat"]["id"] for each in listing["sideChats"]] == [side["id"]]
    assert "fake" in listing["harnesses"]
    assert side["id"] not in {e["payload"]["id"] for e in events if e["topic"] == CHANGED}
    assert {e["payload"]["chat"]["id"] for e in events if e["topic"] == SIDE_CHANGED} == {
        side["id"]
    }


async def test_a_copy_its_harness_did_not_tell_is_told_in_the_kernels_first_message() -> None:
    agent, local = CopyingFakeHarness(answer=answer, told=False), place()
    async with running(None, agent, local) as kernel:
        main = await main_session(kernel)
        side = (await kernel.call("kernel.sideChats.open", {"id": main["id"]}))["chat"]
        await settled(kernel)
        page = await chat(kernel, side["id"])

    [(_, copy)] = agent.copies
    assert copy.note not in agent.launches[side["id"]].environment.get("FAKE_INSTRUCTIONS", "")
    assert agent.session(side["id"]).received == [copy.note + FIRST]
    assert texts(page)[-2] == ("kernel", copy.note + FIRST)


async def test_the_session_goes_on_untouched_while_it_works() -> None:
    agent, local = CopyingFakeHarness(), place()
    async with running(None, agent, local) as kernel:
        main = await create(kernel, place="local", name="Release notes")
        await kernel.call("kernel.sessions.send", {"id": main["id"], "text": ASKED})
        agent.session(main["id"]).play(Takes(ASKED))
        await settled(kernel)
        launched = agent.launches[main["id"]]
        side = (await kernel.call("kernel.sideChats.open", {"id": main["id"]}))["chat"]
        await kernel.call("kernel.sessions.send", {"id": side["id"], "text": "Which comes first?"})
        await settled(kernel)
        working = await kernel.call("kernel.sessions.get", {"id": main["id"]})

    assert working["state"] == "working"
    assert agent.launches[main["id"]] is launched
    assert agent.session(main["id"]).received == [ASKED]
    assert agent.session(side["id"]).received == ["Which comes first?"]


async def test_send_back_gives_the_session_one_summary_from_the_side_chat() -> None:
    agent, local = CopyingFakeHarness(answer=answer), place()
    async with running(None, agent, local) as kernel:
        main = await main_session(kernel)
        side = (await kernel.call("kernel.sideChats.open", {"id": main["id"]}))["chat"]
        writing = await kernel.call("kernel.sideChats.sendBack", {"id": side["id"]})
        twice = await kernel.call("kernel.sideChats.sendBack", {"id": side["id"]})
        with anyio.fail_after(10):
            while (await side_chats(kernel))["sideChats"][0]["sendBack"]["state"] == "writing":  # noqa: ASYNC110 - the API is polled
                await anyio.sleep(0.1)
        await settled(kernel)
        sent = (await side_chats(kernel))["sideChats"][0]
        page = await chat(kernel, main["id"])

    assert writing["sendBack"]["state"] == twice["sendBack"]["state"] == "writing"
    assert agent.session(side["id"]).received == [SUMMARY]
    assert sent["sendBack"]["state"] == "sent"
    assert agent.session(main["id"]).received == [ASKED, f"{SETTLED}\n\n{SENT_BACK}"]
    summary = [e for e in page["events"] if e["kind"] == "message"][-2]
    assert summary["text"] == SETTLED
    assert summary["sender"] == {"kind": "session", "session": side["id"], "sideChat": True}


async def test_closing_ends_its_agent_and_keeps_its_conversation_until_the_session_goes() -> None:
    agent, local = CopyingFakeHarness(answer=answer), place()
    async with running(None, agent, local) as kernel:
        main = await main_session(kernel)
        side = (await kernel.call("kernel.sideChats.open", {"id": main["id"]}))["chat"]
        await kernel.call("kernel.sessions.send", {"id": side["id"], "text": "Which comes first?"})
        await settled(kernel)
        closed = await kernel.call("kernel.sideChats.close", {"id": side["id"]})
        kept = await chat(kernel, side["id"])
        refused = await refusal(kernel, "kernel.sideChats.sendBack", {"id": side["id"]})
        await kernel.call("kernel.sessions.end", {"id": main["id"]})
        await kernel.call("kernel.sessions.remove", {"id": main["id"]})
        gone = await side_chats(kernel)

    assert closed["chat"]["state"] == "ended"
    assert agent.session(side["id"]).ended
    assert not agent.session(main["id"]).ended or main["id"] in agent.sessions
    assert ("agent", "Echo: Which comes first?") in texts(kept)
    assert refused.data["reason"] == "the side chat is closed"
    assert gone["sideChats"] == []


async def test_ending_the_session_closes_its_open_side_chat() -> None:
    agent, local = CopyingFakeHarness(answer=answer), place()
    async with running(None, agent, local) as kernel:
        main = await main_session(kernel)
        side = (await kernel.call("kernel.sideChats.open", {"id": main["id"]}))["chat"]
        await kernel.call("kernel.sessions.end", {"id": main["id"]})
        [after] = (await side_chats(kernel))["sideChats"]

    assert after["chat"]["id"] == side["id"]
    assert after["chat"]["state"] == "ended"


async def test_a_restart_keeps_the_side_chat_and_every_state(tmp_path: Path) -> None:
    agent, local = CopyingFakeHarness(answer=answer), place()
    async with running(tmp_path, agent, local) as kernel:
        main = await main_session(kernel)
        side = (await kernel.call("kernel.sideChats.open", {"id": main["id"]}))["chat"]
        await kernel.call("kernel.sessions.send", {"id": side["id"], "text": "Which comes first?"})
        await settled(kernel)
        before = (await kernel.call("kernel.sessions.get", {"id": main["id"]}))["state"]
    async with running(tmp_path, agent, local) as kernel:
        await settled(kernel)
        sessions = await listed(kernel)
        [kept] = (await side_chats(kernel))["sideChats"]
        page = await chat(kernel, side["id"])

    assert [(s["id"], s["state"]) for s in sessions] == [(main["id"], before)]
    assert (kept["chat"]["id"], kept["chat"]["state"], kept["session"]) == (
        side["id"],
        "idle",
        main["id"],
    )
    assert len(agent.copies) == 1
    assert ("agent", "Echo: Which comes first?") in texts(page)


async def test_a_harness_that_cannot_copy_offers_no_side_chat() -> None:
    agent, local = FakeHarness(answer=answer), place()
    async with running(None, agent, local) as kernel:
        main = await main_session(kernel)
        refused = await refusal(kernel, "kernel.sideChats.open", {"id": main["id"]})
        listing = await side_chats(kernel)

    assert refused.data["reason"] == "Fake cannot copy a conversation"
    assert listing["sideChats"] == []
    assert "fake" not in listing["harnesses"]


async def test_the_side_chat_writes_the_sessions_notes_and_sends_no_messages() -> None:
    agent, local = CopyingFakeHarness(answer=answer), place()
    async with running(None, agent, local) as kernel:
        main = await main_session(kernel)
        other = await create(kernel, place="local", name="Build checks")
        side = (await kernel.call("kernel.sideChats.open", {"id": main["id"]}))["chat"]
        mine = key(local, side["id"])
        note = await kernel.call(
            "kernel.notes.create", {"key": mine, "title": "Plan", "content": "<p>Plan</p>"}
        )
        sending = await refusal(
            kernel, "kernel.messages.send", {"key": mine, "to": other["id"], "text": "Hello"}
        )
        to_side = await refusal(
            kernel,
            "kernel.messages.send",
            {"key": key(local, other["id"]), "to": side["id"], "text": "Hello"},
        )

    assert (note["writer"], note["holders"]) == (main["id"], [main["id"]])
    assert "a side chat sends no messages" in sending.data["reason"]
    assert to_side.data["reason"] == f"there is no session {side['id']}"


async def test_a_side_chat_copies_the_conversation_its_agent_names_before_it_is_kept() -> None:
    agent, local = CopyingFakeHarness(answer=answer), place()
    async with running(None, agent, local) as kernel:
        main = await main_session(kernel)
        # Why: the agent's new state is shown before the kernel keeps its conversation.
        await kernel.sessions.update(main["id"], conversation=None)
        side = (await kernel.call("kernel.sideChats.open", {"id": main["id"]}))["chat"]
        after = await kernel.call("kernel.sessions.get", {"id": main["id"]})

    [(_, copy)] = agent.copies
    assert copy.conversation == after["conversation"] == f"conversation-{main['id']}"
    assert side["conversation"] == f"copy-{side['id']}"


class Failing(CopyingFakeHarness):
    """Copies whose agent fails once the copy is made: at `start`, it does not open; at
    `notice`, it ends before the kernel tells it what it is."""

    def __init__(self, at: str) -> None:
        super().__init__(answer=answer, told=at != "notice")
        self.at = at

    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[FakeSession]:
        copied = running.launch.conversation == f"copy-{running.session}"
        if self.at == "start" and copied:
            raise HarnessError("the copy did not open")
        async with super().open(running, place) as session:
            if self.at == "notice" and copied and not session.ended:
                session.play(Ends())
            yield session


@pytest.mark.parametrize("at", ["start", "notice"])
async def test_a_side_chat_that_fails_leaves_no_copy_in_its_harness_files(at: str) -> None:
    agent = Failing(at)
    async with running(None, agent, place()) as kernel:
        main = await main_session(kernel)
        refused = await refusal(kernel, "kernel.sideChats.open", {"id": main["id"]})

    assert refused.data["reason"].startswith(
        "the agent did not start" if at == "start" else "the side chat was not told it is a copy"
    )
    [(_, copy)] = agent.copies
    [discarded] = agent.discarded
    assert discarded.conversation == f"copy-{discarded.session}" != copy.conversation

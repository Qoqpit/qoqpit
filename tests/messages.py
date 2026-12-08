"""Calls and checks the tests of messages between agents make."""

import json
from pathlib import Path
from typing import Any

import anyio

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.chats import CHAT_CHANGED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.messages import MESSAGES_CHANGED
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat
from tests.sessions import create, received, running


def place() -> FakePlace:
    """The local place, the one where sessions get their message keys."""
    return FakePlace("local", "This computer")


def answering() -> FakeHarness:
    """A harness whose agents take every message they are given and finish at once."""
    return FakeHarness(answer=lambda _: [Finishes()])


def identity(place: FakePlace, session: str) -> dict[str, Any]:
    """What the kernel installed for the session: its id, its key and the API's address."""
    path = f"{place.LAUNCHES}/{message_launch(session)}/identity.json"
    found: dict[str, Any] = json.loads(place.files[path].data)
    return found


def key(place: FakePlace, session: str) -> str:
    found: str = identity(place, session)["key"]
    return found


async def message(kernel: Kernel, method: str, **params: Any) -> dict[str, Any]:
    result: dict[str, Any] = await kernel.call(f"kernel.messages.{method}", params)
    await anyio.wait_all_tasks_blocked()
    return result


async def listed(kernel: Kernel, session: str, **params: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = (await message(kernel, "list", session=session, **params))[
        "messages"
    ]
    return found


def watching(kernel: Kernel) -> Connection:
    connection = Connection()
    kernel.events.subscribe(connection, [MESSAGES_CHANGED], None)
    return connection


def states(connection: Connection) -> list[tuple[str, str]]:
    """Each change of a message published, as its text and new state."""
    return [(e["payload"]["text"], e["payload"]["state"]) for e in received(connection)]


async def reached(
    kernel: Kernel, session: str, state: str = "delivered", offers: int = 1
) -> list[dict[str, Any]]:
    """The session's messages, once one of them is in `state`, offered `offers` times;
    waited for on their events, since the kernel keeps them in threads, and a task that
    waits for a thread counts as blocked."""
    wake = [anyio.Event()]
    kernel.events.listen(MESSAGES_CHANGED, lambda _: wake[0].set())
    with anyio.fail_after(5):
        while True:
            wake[0] = anyio.Event()
            found = await listed(kernel, session)
            if any((m["state"], m["offers"]) == (state, offers) for m in found):
                return found
            await wake[0].wait()


def taken(page: dict[str, Any]) -> list[str]:
    return [e["text"].split("\n")[-1] for e in page["events"] if e["kind"] == "message"]


async def offered_when_stopped(tmp_path: Path, harness: FakeHarness, local: FakePlace) -> str:
    """A worker session whose agent is busy, with a message from a planner offered to it
    as the kernel stops: the conversation keeps it as waiting and the message is offered,
    whether or not the harness took it before the stop."""
    async with running(tmp_path, harness, local) as kernel:
        planner = await create(kernel, place="local")
        worker = await create(kernel, place="local")
        agent = harness.session(worker["id"])
        agent.native_receipts = False
        agent.play(Takes("Work."))
        await anyio.wait_all_tasks_blocked()
        await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
        await reached(kernel, worker["id"], "offered")
    found: str = worker["id"]
    return found


def following(kernel: Kernel) -> Connection:
    """A page that follows the conversations, told what came before it too."""
    page = Connection()
    kernel.events.subscribe(page, [CHAT_CHANGED], 0)
    return page


def gone(page: Connection) -> list[str]:
    return [e["payload"]["event"]["id"] for e in received(page) if e["payload"]["gone"]]


def copies(page: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in page["events"] if e["kind"] == "message" and e["text"].endswith("Hi.")]


async def shown(kernel: Kernel, session: str, count: int) -> dict[str, Any]:
    """The session's conversation once it shows `count` copies of the message."""
    wake = [anyio.Event()]
    kernel.events.listen(CHAT_CHANGED, lambda _: wake[0].set())
    with anyio.fail_after(5):
        while True:
            wake[0] = anyio.Event()
            if len(copies(page := await chat(kernel, session))) >= count:
                return page
            await wake[0].wait()


async def shown_turn(kernel: Kernel, session: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The session's conversation and its one turn of another session's words, once shown:
    a message is delivered once the agent takes its Enter, and its turn shows once the
    agent's transcript records it, a moment later under load."""
    with anyio.fail_after(5):
        while True:
            page: dict[str, Any] = await kernel.call("kernel.sessions.chat", {"id": session})
            turns = [row for row in page["events"] if row["sender"]["kind"] == "session"]
            if turns:
                [turn] = turns
                return page, turn
            await anyio.sleep(0.01)

"""The relay of agents' messages from a place without the kernel's address: requests left
in a session's outbox in the place, written as the command writes them, and the kernel's
answers read back, on a place in memory that stands for one over SSH."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.message_envelopes import COMMAND, FOLDER_VARIABLE, IDENTITY
from qoqpit.kernel.message_records import answers_launch, message_launch, outbox_launch
from qoqpit.kernel.message_relay import DONE, OUTBOX
from qoqpit.kernel.page_command_records import COMMAND as PAGE_COMMAND
from qoqpit.kernel.page_command_records import INSTRUCTIONS as PAGE_INSTRUCTIONS
from qoqpit.kernel.places import PLACES, PlaceState
from qoqpit.testing.fake_harness import Ends, FakeHarness
from qoqpit.testing.places import FakePlace
from tests.chats import chat
from tests.messages import answering, key, listed, message, place, reached, watching
from tests.sessions import create, received
from tests.test_session_resume import settled

pytestmark = pytest.mark.anyio

FAR = "ssh-test"
SEND = "kernel.messages.send"


def far_place() -> FakePlace:
    return FakePlace(FAR, "Remote through SSH")


@asynccontextmanager
async def running(
    data: Path | None, harness: FakeHarness, local: FakePlace, far: FakePlace
) -> AsyncIterator[Kernel]:
    """A kernel with the local place and the far one, whose relays try again at once."""
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", local)
    kernel.contributions.add(PLACES, "far", far)
    kernel.messages.relays.retry = 0.02
    async with kernel.running():
        yield kernel


def identity(far: FakePlace, session: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        far.files[f"{far.LAUNCHES}/{message_launch(session)}/{IDENTITY}"].data
    )
    return found


def ask(far: FakePlace, session: str, method: str, params: dict[str, Any], **line: str) -> str:
    """Leave a request in the session's outbox as its command does, and return its id."""
    found, id = identity(far, session), str(uuid4())
    request = {"id": id, "method": method, "params": params, "key": found["key"]} | line
    far.append_file(f"{found['outbox']}/{OUTBOX}", (json.dumps(request) + "\n").encode())
    return id


async def answer(far: FakePlace, session: str, id: str) -> dict[str, Any]:
    """The kernel's answer to the request, once it is in the session's answers folder."""
    path = f"{identity(far, session)['answers']}/{id}.json"
    with anyio.fail_after(5):
        while path not in far.files:  # noqa: ASYNC110 - the place's files are polled
            await anyio.sleep(0.01)
    found: dict[str, Any] = json.loads(far.files[path].data)
    return found


def done(far: FakePlace, session: str) -> list[str]:
    path = f"{identity(far, session)['answers']}/{DONE}"
    named: list[str] = json.loads(far.files[path].data)["done"]
    return named


async def test_a_session_elsewhere_gets_its_two_commands_without_the_kernels_address() -> None:
    harness, local, far = answering(), place(), far_place()
    async with running(None, harness, local, far) as kernel:
        session = await create(kernel, place=FAR)

    id = session["id"]
    found = identity(far, id)
    prefix = f"{far.LAUNCHES}/{message_launch(id)}"
    environment = harness.launches[id].environment
    assert set(found) == {"session", "key", "outbox", "answers"}
    assert found["session"] == id
    assert found["outbox"] == f"{far.LAUNCHES}/{outbox_launch(id)}"
    assert found["answers"] == f"{far.LAUNCHES}/{answers_launch(id)}"
    assert sorted(path for path in far.files if path.startswith(prefix)) == [
        f"{prefix}/{IDENTITY}",
        f"{prefix}/{COMMAND}",
        f"{prefix}/{PAGE_COMMAND}",
    ]
    assert far.modes[f"{prefix}/{COMMAND}"] == 0o700
    assert far.modes[f"{prefix}/{PAGE_COMMAND}"] == 0o700
    assert far.modes[f"{prefix}/{IDENTITY}"] == 0o600
    assert environment[FOLDER_VARIABLE] == prefix
    assert f'"${FOLDER_VARIABLE}/{COMMAND}" peers' in environment["FAKE_INSTRUCTIONS"]
    assert PAGE_INSTRUCTIONS in environment["FAKE_INSTRUCTIONS"]
    assert "qoqpit-note" not in environment["FAKE_INSTRUCTIONS"]
    assert found["key"] not in json.dumps(kernel.sessions.records[id].model_dump(mode="json"))


async def test_a_remote_agent_sends_replies_reads_and_lists_through_its_outbox() -> None:
    harness, local, far = answering(), place(), far_place()
    async with running(None, harness, local, far) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        worker = (await create(kernel, place=FAR, name="Remote Worker"))["id"]

        peers = await answer(far, worker, ask(far, worker, "kernel.messages.peers", {}))
        params = {"key": identity(far, worker)["key"], "to": planner, "text": "Tests are green."}
        sent = await answer(far, worker, ask(far, worker, SEND, params | {"id": "far-0001"}))
        await reached(kernel, planner)
        (event,) = (await chat(kernel, planner))["events"]
        reply = await message(
            kernel, "reply", key=key(local, planner), to="far-0001", text="Merge it."
        )
        await reached(kernel, worker)
        (given,) = (await chat(kernel, worker))["events"]
        inbox = await answer(far, worker, ask(far, worker, "kernel.messages.list", {"inbox": True}))
        read = await answer(
            far, worker, ask(far, worker, "kernel.messages.read", {"id": reply["id"]})
        )
        history = await answer(far, worker, ask(far, worker, "kernel.messages.list", {}))
        wake = {"minutes": [0], "text": "Look again."}
        woken = await answer(far, worker, ask(far, worker, "kernel.wakes.set", wake))

    assert [peer["name"] for peer in peers["result"]["peers"]] == ["Planner"]
    assert (sent["result"]["id"], sent["result"]["sender"]) == ("far-0001", worker)
    assert event["sender"] == {"kind": "session", "session": worker}
    assert "Reply: " in event["text"]
    assert f"reply {reply['id']}" in given["text"].split("\n")[0]
    assert [m["id"] for m in inbox["result"]["messages"]] == [reply["id"]]
    assert read["result"]["state"] == "read"
    assert [m["id"] for m in history["result"]["messages"]] == ["far-0001", reply["id"]]
    assert woken["result"]["wake"]["minutes"] == [0]
    assert len(done(far, worker)) == 6


async def test_a_request_with_another_sessions_key_is_refused_and_acts_for_no_one_else() -> None:
    harness, local, far = answering(), place(), far_place()
    async with running(None, harness, local, far) as kernel:
        planner = (await create(kernel, place="local", name="Planner"))["id"]
        worker = (await create(kernel, place=FAR, name="Remote Worker"))["id"]
        other = (await create(kernel, place=FAR, name="Other"))["id"]
        await message(kernel, "send", key=key(local, planner), to=worker, text="Hi.")
        foreign = identity(far, other)["key"]
        params = {"key": foreign, "to": planner, "text": "As another."}
        claimed = await answer(far, worker, ask(far, worker, SEND, params, key=foreign))
        forged = f"{worker}.{'0' * 64}"
        forging = await answer(far, worker, ask(far, worker, SEND, params, key=forged))
        unknown = await answer(far, worker, ask(far, worker, "kernel.sessions.end", {}))
        far.append_file(f"{identity(far, worker)['outbox']}/{OUTBOX}", b"not a request\n")
        peers = await answer(
            far, worker, ask(far, worker, "kernel.messages.peers", {"session": other})
        )
        inbox = await answer(
            far, worker, ask(far, worker, "kernel.messages.list", {"session": planner})
        )
        wake = await answer(far, worker, ask(far, worker, "kernel.wakes.get", {"session": other}))
        kept = await listed(kernel, planner)

    refusal = {"code": -32004, "message": "Refused"}
    reason = {"reason": "the message key is not this session's"}
    assert claimed == forging == {"error": refusal | {"data": reason}}
    assert unknown == {"error": {"code": -32601, "message": "Method not found"}}
    assert [m["text"] for m in kept] == ["Hi."]
    assert {peer["name"] for peer in peers["result"]["peers"]} == {"Planner", "Other"}
    assert [m["text"] for m in inbox["result"]["messages"]] == ["Hi."]
    assert wake["result"]["session"] == worker
    assert foreign not in json.dumps([claimed, forging, peers, inbox, wake])


async def test_requests_left_while_the_place_is_unreachable_are_answered_once_it_is_back() -> None:
    harness, local, far = answering(), place(), far_place()
    async with running(None, harness, local, far) as kernel:
        planner = (await create(kernel, place="local"))["id"]
        worker = (await create(kernel, place=FAR))["id"]
        params = {"key": identity(far, worker)["key"], "to": planner, "text": "Kept."}
        far.reachable = PlaceState(reachable=False, reason="the connection dropped")
        first = ask(far, worker, SEND, params | {"id": "kept-0001"})
        again = ask(far, worker, SEND, params | {"id": "kept-0001"})
        await anyio.sleep(0.2)
        before = await listed(kernel, planner)
        far.reachable = PlaceState(reachable=True)
        answers = [await answer(far, worker, id) for id in (first, again)]
        after = await listed(kernel, planner)

    assert before == []
    assert [found["result"]["id"] for found in answers] == ["kept-0001", "kept-0001"]
    assert [(m["id"], m["text"]) for m in after] == [("kept-0001", "Kept.")]


async def test_requests_left_while_the_kernel_was_away_are_answered_once_and_never_again(
    tmp_path: Path,
) -> None:
    harness, local, far = answering(), place(), far_place()
    async with running(tmp_path, harness, local, far) as kernel:
        planner = (await create(kernel, place="local"))["id"]
        worker = (await create(kernel, place=FAR))["id"]
    params = {"key": identity(far, worker)["key"], "to": planner, "text": "While away."}
    first = ask(far, worker, SEND, params | {"id": "away-0001"})
    retried = ask(far, worker, SEND, params | {"id": "away-0001"})

    async with running(tmp_path, harness, local, far) as kernel:
        answers = [await answer(far, worker, id) for id in (first, retried)]
        sent = await reached(kernel, planner)
    kept = (tmp_path / "messages.json").read_bytes()
    named = done(far, worker)

    async with running(tmp_path, harness, local, far) as kernel:
        events = watching(kernel)
        await anyio.sleep(0.2)
        again = await listed(kernel, planner)

    assert [found["result"]["id"] for found in answers] == ["away-0001", "away-0001"]
    assert [m["id"] for m in sent] == [m["id"] for m in again] == ["away-0001"]
    assert named == [first, retried]
    assert received(events) == []
    assert (tmp_path / "messages.json").read_bytes() == kept
    assert identity(far, worker)["key"] not in (tmp_path / "messages.json").read_text()


async def test_what_an_ended_agent_left_is_answered_before_its_session_is_launched_again() -> None:
    harness, local, far = answering(), place(), far_place()
    async with running(None, harness, local, far) as kernel:
        planner = (await create(kernel, place="local"))["id"]
        worker = (await create(kernel, place=FAR))["id"]
        harness.session(worker).play(Ends())
        await settled(kernel, worker, "interrupted")
        outbox = identity(far, worker)["outbox"]
        far.reachable = PlaceState(reachable=False, reason="the connection dropped")
        params = {"key": identity(far, worker)["key"], "to": planner, "text": "Left behind."}
        ask(far, worker, SEND, params | {"id": "left-0001"})
        await anyio.sleep(0.1)
        far.reachable = PlaceState(reachable=True)
        await kernel.call("kernel.sessions.resume", {"id": worker})
        sent = await listed(kernel, planner)

    assert [m["id"] for m in sent] == ["left-0001"]
    assert f"{outbox}/{OUTBOX}" not in far.files


async def test_the_places_part_goes_with_the_session() -> None:
    harness, local, far = answering(), place(), far_place()
    async with running(None, harness, local, far) as kernel:
        worker = (await create(kernel, place=FAR))["id"]
        ask(far, worker, "kernel.messages.peers", {})
        await answer(far, worker, ask(far, worker, "kernel.messages.peers", {}))
        await kernel.call("kernel.sessions.end", {"id": worker})

    launches = (message_launch(worker), outbox_launch(worker), answers_launch(worker))
    assert not [path for path in far.files if path.split("/")[3] in launches]

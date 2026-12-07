"""Retries through the public session methods using private fake agents."""

import json
from asyncio import gather
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest
from starlette.testclient import TestClient, WebSocketTestSession

from qoqpit.kernel.api.table import INPUT_UNCERTAIN, REFUSED, RpcError
from qoqpit.kernel.api.web import create_app
from qoqpit.kernel.chat_state import Chat
from qoqpit.kernel.chat_store import Change, ChatStore
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Delivery, Running, Usage
from qoqpit.kernel.input_confirmation import FileBoundary, WaitingInput
from qoqpit.kernel.places import InputUncertainError, Place, TerminalInfo, TerminalSpec
from qoqpit.testing.fake_harness import FakeHarness, FakeSession, Finishes, Says
from qoqpit.testing.places import FakePlace
from tests.sessions import IN_A_TERMINAL, create, listed, refusal, running
from tests.test_web import PORT, http_answer, request
from tests.test_web_calls import Gate, app_kernel

START = "kernel.sessions.create"
SEND = "kernel.sessions.send"
CHAT = "kernel.sessions.chat"
FIRST = "First message"
TEXT = "Run the checks"
SESSION = {"harness": "fake", "place": "fake", "folder": "/work"}


def echo(text: str) -> list[Says | Finishes]:
    return [Says(f"Echo: {text}", Usage("reply", "fake-small")), Finishes()]


class GatedOpening(FakeHarness):
    def __init__(self) -> None:
        super().__init__(answer=echo)
        self.gate = Gate()

    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[FakeSession]:
        await self.gate.hold()
        async with super().open(running, place) as agent:
            yield agent


def result(client: TestClient, method: str, params: dict[str, Any] | None = None) -> Any:
    reply = http_answer(client, request(method, params))
    assert "result" in reply, reply
    return reply["result"]


def disconnect(socket: WebSocketTestSession, read: Gate, method: str) -> None:
    socket.send_json(request(method, id=2))
    assert read.started.wait(5)
    socket.close()
    assert read.finished.wait(2)


def messages(page: dict[str, Any], sender: str) -> list[str]:
    return [
        row["text"]
        for row in page["events"]
        if row["kind"] == "message" and row["sender"]["kind"] == sender
    ]


async def wait_for_chat(kernel: Kernel, id: str, expected: str, count: int = 1) -> dict[str, Any]:
    with anyio.fail_after(5):
        while True:
            page: dict[str, Any] = await kernel.call(CHAT, {"id": id})
            if messages(page, "agent").count(expected) >= count:
                return page
            await anyio.sleep(0.01)


def test_lost_start_reply_reuses_the_accepted_session_and_its_first_message(tmp_path: Path) -> None:
    harness, place, read = GatedOpening(), FakePlace(), Gate()
    kernel = app_kernel(place, harness, tmp_path)
    slow = read.method(kernel)
    params = SESSION | {"operationKey": "start-after-disconnect", "message": FIRST}
    with TestClient(create_app(kernel, PORT)) as client:
        with client.websocket_connect("/api/v1/ws") as socket:
            socket.send_json(request(START, params))
            assert harness.gate.started.wait(5)
            (accepted,) = result(client, "kernel.sessions.list")["sessions"]
            assert accepted["state"] == "starting"
            disconnect(socket, read, slow)
            assert client.portal is not None
            client.portal.call(harness.gate.release.set)

        assert client.portal is not None
        retried = result(client, START, params)
        sessions = result(client, "kernel.sessions.list")["sessions"]
        pages = [
            client.portal.call(wait_for_chat, kernel, item["id"], f"Echo: {FIRST}")
            for item in sessions
        ]
        entries = [text for page in pages for text in messages(page, "person")]
        turns = [text for page in pages for text in messages(page, "agent")]
        counts = (
            f"{len(sessions)} sessions, {len(entries)} first messages, {len(turns)} agent turns"
        )
        assert (retried["id"], len(sessions), entries, turns) == (
            accepted["id"],
            1,
            [FIRST],
            [f"Echo: {FIRST}"],
        ), counts
        assert pages[0]["waiting"] == []
        assert harness.session(accepted["id"]).received == [FIRST]


def test_lost_send_reply_reuses_the_accepted_submission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, place, gate, read = FakeHarness(answer=echo), FakePlace(), Gate(), Gate()
    recording = Gate()
    kernel = app_kernel(place, harness, tmp_path)
    slow = read.method(kernel)
    original = FakeSession.send
    original_record = ChatStore.record

    async def held_send(agent: FakeSession, text: str) -> Delivery:
        if not gate.started.is_set():
            await gate.hold()
        return await original(agent, text)

    async def held_record(store: ChatStore, id: str, chat: Chat, changes: list[Change]) -> None:
        if any(replaces is not None for _, replaces in changes):
            await recording.hold()
        await original_record(store, id, chat, changes)

    monkeypatch.setattr(FakeSession, "send", held_send)
    monkeypatch.setattr(ChatStore, "record", held_record)
    with TestClient(create_app(kernel, PORT)) as client:
        session = result(client, START, SESSION)["id"]
        params = {"id": session, "operationKey": "send-after-disconnect", "text": TEXT}
        with client.websocket_connect("/api/v1/ws") as socket:
            socket.send_json(request(SEND, params))
            assert gate.started.wait(5)
            (submission,) = result(client, CHAT, {"id": session})["waiting"]
            assert submission["text"] == TEXT
            disconnect(socket, read, slow)
            assert client.portal is not None
            client.portal.call(gate.release.set)

        assert client.portal is not None
        try:
            assert recording.started.wait(5)
            first_retry, second_retry = [
                client.portal.start_task_soon(kernel.call, SEND, params) for _ in range(2)
            ]
            client.portal.call(anyio.wait_all_tasks_blocked)
        finally:
            client.portal.call(recording.release.set)
        retried = first_retry.result(5)
        assert retried == second_retry.result(5)
        attempts = max(1, len(harness.session(session).received))
        page = client.portal.call(wait_for_chat, kernel, session, f"Echo: {TEXT}", attempts)
        turns = [row for row in page["events"] if row["sender"]["kind"] == "person"]
        assert (len(turns), len(harness.session(session).received)) == (1, 1), (
            submission["id"],
            retried["event"]["id"],
            [row["id"] for row in turns],
        )
        assert retried == {"delivery": "delivered", "event": turns[0]}
        assert messages(page, "agent") == [f"Echo: {TEXT}"]
        assert page["waiting"] == []
        assert harness.session(session).received == [TEXT]


@pytest.mark.anyio
async def test_concurrent_requests_for_the_same_start_have_one_effect(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        start = SESSION | {"operationKey": "start"}
        first, second = await gather(kernel.call(START, start), kernel.call(START, start))
        assert first["id"] == second["id"]
        assert len(await listed(kernel)) == 1


@pytest.mark.anyio
async def test_concurrent_requests_for_the_same_send_have_one_effect(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = (await create(kernel))["id"]
        send = {"id": session, "operationKey": "send", "text": TEXT}
        first, second = await gather(kernel.call(SEND, send), kernel.call(SEND, send))
        assert first["event"]["id"] == second["event"]["id"]
        assert harness.session(session).received == [TEXT]


@pytest.mark.anyio
async def test_start_retries_reconcile_after_a_kernel_restart(tmp_path: Path) -> None:
    harness, place = FakeHarness(answer=echo), FakePlace()
    start = SESSION | {"operationKey": "durable-start", "message": FIRST}
    async with running(tmp_path, harness, place) as kernel:
        session = (await kernel.call(START, start))["id"]
        await wait_for_chat(kernel, session, f"Echo: {FIRST}")

    async with running(tmp_path, harness, place) as kernel:
        assert (await kernel.call(START, start))["id"] == session
        assert [row["id"] for row in await listed(kernel)] == [session]
        page = await kernel.call(CHAT, {"id": session})
        assert messages(page, "person") == [FIRST]
        assert harness.session(session).received == [FIRST]


@pytest.mark.anyio
async def test_send_retries_reconcile_after_a_kernel_restart(tmp_path: Path) -> None:
    harness, place = FakeHarness(answer=echo), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        session = (await create(kernel))["id"]
        send = {"id": session, "operationKey": "durable-send", "text": TEXT}
        await kernel.call(SEND, send)
        await wait_for_chat(kernel, session, f"Echo: {TEXT}")

    async with running(tmp_path, harness, place) as kernel:
        assert (await kernel.call(SEND, send))["event"]["text"] == TEXT
        page = await kernel.call(CHAT, {"id": session})
        assert messages(page, "person") == [TEXT]
        assert harness.session(session).received == [TEXT]


@pytest.mark.anyio
async def test_reusing_a_start_key_with_changed_input_is_refused(tmp_path: Path) -> None:
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        start = SESSION | {"operationKey": "intent"}
        await kernel.call(START, start)
        changed = await refusal(kernel, START, start | {"folder": "/other"})
        assert "operation key" in changed.data["reason"].lower()
        assert len(await listed(kernel)) == 1


@pytest.mark.anyio
async def test_reusing_a_send_key_with_changed_input_is_refused(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = (await create(kernel))["id"]
        send = {"id": session, "operationKey": "intent", "text": TEXT}
        await kernel.call(SEND, send)
        changed = await refusal(kernel, SEND, send | {"instruction": "Answer briefly."})
        assert "operation key" in changed.data["reason"].lower()
        assert harness.session(session).received == [TEXT]


@pytest.mark.anyio
async def test_new_keys_and_unkeyed_calls_are_independent_submissions(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = (await create(kernel))["id"]
        plain = {"id": session, "text": TEXT}
        await kernel.call(SEND, plain | {"operationKey": "first"})
        await kernel.call(SEND, plain | {"operationKey": "second"})
        await kernel.call(SEND, plain)
        assert harness.session(session).received == [TEXT, TEXT, TEXT]

        other = (await create(kernel))["id"]
        await kernel.call(SEND, plain | {"id": other, "operationKey": "first"})
        assert harness.session(other).received == [TEXT]


@pytest.mark.anyio
async def test_a_retried_uncertain_send_keeps_the_same_submission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, place = FakeHarness(), FakePlace()
    attempts: list[str] = []

    async def lost_enter(agent: FakeSession, message: WaitingInput) -> Delivery | None:
        if not await message.begin_paste(FileBoundary(agent.transcript)):
            return None
        attempts.append(message.text)
        await message.unconfirmed()
        raise InputUncertainError("the Enter was not confirmed")

    monkeypatch.setattr(FakeSession, "try_input", lost_enter)
    async with running(tmp_path, harness, place) as kernel:
        session = (await create(kernel))["id"]
        send = {"id": session, "operationKey": "uncertain-enter", "text": TEXT}
        first = await refusal(kernel, SEND, send)
        assert first.code == INPUT_UNCERTAIN

    async with running(tmp_path, harness, place) as kernel:
        try:
            retried = await kernel.call(SEND, send)
        except RpcError as retry:
            if retry.code != INPUT_UNCERTAIN:
                raise
            event = retry.data["event"]
        else:
            event = retried["event"]["id"]
        (waiting,) = (await kernel.call(CHAT, {"id": session}))["waiting"]
        assert (event, waiting["id"], waiting["uncertain"]) == (
            first.data["event"],
            first.data["event"],
            True,
        )
        assert attempts == [TEXT]


@pytest.mark.anyio
async def test_an_incomplete_start_keeps_its_identity_across_restart_until_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, place = FakeHarness(), FakePlace()
    start = SESSION | {"operationKey": "unconfirmed-first-message", "message": FIRST}

    async def lost_first_message(_agent: FakeSession, _text: str) -> Delivery:
        raise InputUncertainError("the first message could have been taken")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(FakeSession, "send", lost_first_message)
        async with running(tmp_path, harness, place) as kernel:
            original = await refusal(kernel, START, start)
            session = original.data["id"]
            assert original.data["operation"] == "uncertain"

    async with running(tmp_path, harness, place) as kernel:
        repeated = await refusal(kernel, START, start)
        assert repeated.data["operation"] == "uncertain"
        assert repeated.data["id"] == session
        assert list(harness.launches) == [session]

        await kernel.call("kernel.sessions.end", {"id": session})
        assert (await kernel.call(START, start))["id"] == session
        await kernel.call("kernel.sessions.remove", {"id": session})
        assert (await kernel.call(START, start))["id"] != session


@pytest.mark.anyio
async def test_a_start_without_confirmation_stays_unknown_across_kernel_restarts(
    tmp_path: Path,
) -> None:
    class UnconfirmedPlace(FakePlace):
        async def start(self, spec: TerminalSpec) -> TerminalInfo:
            await super().start(spec)
            raise FileNotFoundError("the worker lost a file after starting the terminal")

    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), UnconfirmedPlace()
    start = SESSION | {"operationKey": "unconfirmed-terminal"}
    stored = tmp_path / "sessions.json"
    async with running(tmp_path, harness, place) as kernel:
        failure = await refusal(kernel, START, start)
        assert failure.code == REFUSED
        assert failure.data["operation"] == "uncertain"
        id = failure.data["id"]
        (record,) = await listed(kernel)
        assert (record["id"], record["state"]) == (id, "unknown")
        (terminal,) = (await kernel.call("kernel.terminals.list"))["terminals"]
        assert (terminal["name"], terminal["alive"]) == (id, True)
    original = stored.read_bytes()

    async with running(tmp_path, harness, place) as kernel:
        recovered = await kernel.call("kernel.sessions.get", {"id": id})
        assert (recovered["state"], recovered["reason"]) == (
            "unknown",
            "the result of starting the session is uncertain",
        )
        again = await refusal(kernel, START, start)
        assert (again.data["id"], again.data["operation"]) == (id, "uncertain")
        assert (await kernel.call("kernel.terminals.list"))["terminals"] == [terminal]
        await kernel.call("kernel.terminals.end", {"place": place.id, "name": id})

    async with running(tmp_path, harness, place) as kernel:
        (historical,) = await listed(kernel)
        assert (historical["id"], historical["state"]) == (id, "unknown")
        assert (await kernel.call("kernel.terminals.list"))["terminals"] == []
    assert stored.read_bytes() == original


@pytest.mark.anyio
async def test_records_without_an_incomplete_start_still_report_that_the_agent_never_started(
    tmp_path: Path,
) -> None:
    moment = "2026-01-01T10:00:00Z"
    record = SESSION | {"name": "Earlier attempt", "created": moment, "active": moment}
    records = [
        record | {"id": "no-operation"},
        record
        | {
            "id": "finished-operation",
            "startOperation": {
                "key": "earlier-start",
                "intent": "earlier-intent",
                "finished": True,
            },
        },
    ]
    (tmp_path / "sessions.json").write_text(json.dumps({"sessions": records}))

    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        assert [(row["id"], row["state"], row["reason"]) for row in await listed(kernel)] == [
            ("no-operation", "interrupted", "the agent never started"),
            ("finished-operation", "interrupted", "the agent never started"),
        ]

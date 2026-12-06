"""Calls on one WebSocket through the API, with gated fake places and harnesses."""

import json
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from qoqpit.kernel.api.table import ApiModel, NoParams
from qoqpit.kernel.api.web import MAX_IN_FLIGHT, POLICY_VIOLATION, create_app
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Running
from qoqpit.kernel.places import PLACES, Place, TerminalInfo
from qoqpit.kernel.session_records import SESSIONS_FILE, SessionInfo
from qoqpit.testing.fake_harness import FakeHarness, FakeSession
from qoqpit.testing.places import FakePlace
from tests.sessions import IN_A_TERMINAL, create, listed, running
from tests.test_web import PORT, http_answer, request

SESSION = {"harness": "fake", "place": "fake", "folder": "/work"}
TERMINAL = {"place": "fake", "name": "keys"}


class Gate:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.finished = threading.Event()
        self.release = anyio.Event()

    async def hold(self) -> None:
        self.started.set()
        try:
            with anyio.fail_after(5):
                await self.release.wait()
        finally:
            self.finished.set()

    def method(self, kernel: Kernel) -> str:
        @kernel.table.namespace("probe").method("read")
        async def hold(_params: NoParams) -> None:
            await self.hold()

        return "probe.read"


def app_kernel(place: FakePlace, harness: FakeHarness, data: Path | None = None) -> Kernel:
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", place)
    return kernel


def saved(data: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = json.loads((data / SESSIONS_FILE).read_text())["sessions"]
    return records


def test_slow_batch_does_not_hold_up_chat_or_terminal_input() -> None:
    gate, place = Gate(), FakePlace()
    kernel = app_kernel(place, FakeHarness())
    slow = gate.method(kernel)
    with TestClient(create_app(kernel, PORT)) as client:
        session = http_answer(client, request("kernel.sessions.create", SESSION))["result"]
        start = TERMINAL | {"command": ["fake-agent"], "folder": "/work"}
        assert "result" in http_answer(client, request("kernel.terminals.start", start))
        with client.websocket_connect("/api/v1/ws") as socket:
            socket.send_json(
                [
                    request(slow, id=1),
                    request("kernel.terminals.send", TERMINAL | {"data": "YQ=="}, id=2),
                    {"jsonrpc": "2.0", "method": "kernel.info"},
                ]
            )
            assert gate.started.wait(5)
            socket.send_json(request("kernel.terminals.send", TERMINAL | {"data": "Yg=="}, id=3))
            socket.send_json(request("kernel.terminals.send", TERMINAL | {"data": "Yw=="}, id=4))
            socket.send_json(request("kernel.sessions.chat", {"id": session["id"]}, id=5))

            replies = [socket.receive_json() for _ in range(3)]
            assert {reply["id"] for reply in replies} == {3, 4, 5}
            assert all("result" in reply for reply in replies)
            assert not gate.finished.is_set()
            assert place.terminals_by_name["keys"].screen == b"abc"
            assert client.portal is not None
            client.portal.call(gate.release.set)
            assert [reply["id"] for reply in socket.receive_json()] == [1, 2]


@pytest.mark.parametrize("already_running", [True, False])
def test_connection_counts_each_batch_member_toward_its_limit(*, already_running: bool) -> None:
    kernel, gate = Kernel(), Gate()
    slow = gate.method(kernel)
    with (
        TestClient(create_app(kernel, PORT)) as client,
        client.websocket_connect("/api/v1/ws") as socket,
    ):
        count = MAX_IN_FLIGHT if already_running else MAX_IN_FLIGHT + 1
        socket.send_json([request(slow, id=id) for id in range(count)])
        if already_running:
            assert gate.started.wait(5)
            socket.send_json(request("kernel.info"))
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == POLICY_VIOLATION
        assert "too many requests in flight" in closed.value.reason
        assert gate.started.is_set() == already_running


class OpeningHarness(FakeHarness):
    def __init__(self, *, fail: bool = False) -> None:
        super().__init__(capabilities=IN_A_TERMINAL)
        self.gate = Gate()
        self.fail = fail

    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[FakeSession]:
        await self.gate.hold()
        if self.fail:
            raise RuntimeError("The fake agent could not open")
        async with super().open(running, place) as session:
            yield session


@pytest.mark.parametrize("fail", [False, True])
def test_disconnect_cancels_reads_but_lets_start_finish_or_remove_its_record(
    tmp_path: Path, *, fail: bool
) -> None:
    harness, place, read = OpeningHarness(fail=fail), FakePlace(), Gate()
    kernel = app_kernel(place, harness, tmp_path)
    slow = read.method(kernel)
    settled = threading.Event()

    def finished(payload: ApiModel) -> None:
        if isinstance(payload, SessionInfo) and payload.state != "starting":
            settled.set()

    kernel.events.listen("kernel.sessions.changed", finished)
    kernel.events.listen("kernel.sessions.removed", lambda _: settled.set())
    with TestClient(create_app(kernel, PORT)) as client:
        with client.websocket_connect("/api/v1/ws") as socket:
            socket.send_json(request("kernel.sessions.create", SESSION, id=1))
            assert harness.gate.started.wait(5)
            socket.send_json(request(slow, id=2))
            assert read.started.wait(5)
            socket.close()
            assert read.finished.wait(2)
            assert not harness.gate.finished.is_set()
            assert client.portal is not None
            client.portal.call(harness.gate.release.set)
            assert settled.wait(5)
        sessions = http_answer(client, request("kernel.sessions.list"))["result"]["sessions"]
        if fail:
            assert sessions == []
            assert saved(tmp_path) == []
            assert place.terminals_by_name == {}
        else:
            (session,) = sessions
            assert session["state"] == "idle"
            assert place.terminals_by_name[session["terminal"]].info.alive
            (record,) = saved(tmp_path)
            assert (record["id"], record["terminal"]) == (session["id"], session["terminal"])


@pytest.mark.anyio
async def test_cancelling_a_start_inside_the_kernel_removes_its_record(tmp_path: Path) -> None:
    harness, place = OpeningHarness(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(create, kernel)
            assert await anyio.to_thread.run_sync(harness.gate.started.wait, 5)
            tasks.cancel_scope.cancel()
        assert await listed(kernel) == []
        assert saved(tmp_path) == []
        assert place.terminals_by_name == {}


class SlowListing(FakePlace):
    def __init__(self) -> None:
        super().__init__()
        self.gate = Gate()

    async def terminals(self) -> list[TerminalInfo]:
        await self.gate.hold()
        return await super().terminals()


def test_unwatch_keeps_its_order_when_watch_is_still_checking_the_place() -> None:
    place = SlowListing()
    kernel = app_kernel(place, FakeHarness())
    with TestClient(create_app(kernel, PORT)) as client:
        start = TERMINAL | {"command": ["fake-agent"], "folder": "/work"}
        assert "result" in http_answer(client, request("kernel.terminals.start", start))
        with client.websocket_connect("/api/v1/ws") as socket:
            socket.send_json(request("kernel.terminals.watch", TERMINAL, id=1))
            assert place.gate.started.wait(5)
            socket.send_json(request("kernel.terminals.unwatch", TERMINAL, id=2))
            socket.send_json(request("kernel.info", id=3))
            assert socket.receive_json()["id"] == 3
            assert client.portal is not None
            client.portal.call(place.gate.release.set)
            ids: list[int] = []
            while len(ids) < 2:
                reply = socket.receive_json()
                if "id" in reply:
                    ids.append(reply["id"])
            assert ids == [1, 2]
            assert client.portal.call(kernel.terminals.holdings) == {}

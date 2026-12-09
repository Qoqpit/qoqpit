"""Terminals through the public API over HTTP and the WebSocket, on the fake place and
on the local place in a private tmux."""

import base64
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import pytest
from starlette.testclient import TestClient, WebSocketTestSession

from qoqpit.kernel.api.table import NEEDS_WEBSOCKET
from qoqpit.kernel.api.web import create_app
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.terminals import OUTPUT
from qoqpit.testing.place_reading import POLISH
from qoqpit.testing.places import FakePlace
from tests.places import own_tmux

PORT = 7800
WAIT = 5


@dataclass(frozen=True)
class Case:
    place: str
    command: list[str]
    typed: str
    """A command line typed into the terminal."""
    shown: str
    """What its output shows."""


CASES = {
    "fake": Case("fake", ["cat"], "hello there\r", "hello there"),
    "local": Case("local", ["sh"], "echo $((6 * 7))\r", "42"),
}


@pytest.fixture(params=sorted(CASES))
def case(request: pytest.FixtureRequest) -> Case:
    return CASES[request.param]


@pytest.fixture
def client(case: Case, tmp_path: Path) -> Iterator[TestClient]:
    data = tmp_path / "data"
    with own_tmux(data):
        kernel = Kernel(data if case.place == "local" else None)
        if case.place == "fake":
            kernel.contributions.add(PLACES, "test", FakePlace())
        with TestClient(create_app(kernel, PORT)) as client:
            yield client
            client.post("/api/v1", json=request("kernel.terminals.end", where(case)))


def request(method: str, params: dict[str, Any], id: int = 1) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id, "method": method, "params": params}


def where(case: Case, name: str = "work") -> dict[str, str]:
    return {"place": case.place, "name": name}


def call(client: TestClient, method: str, params: dict[str, Any]) -> Any:
    answer = client.post("/api/v1", json=request(method, params)).json()
    assert "error" not in answer, answer
    return answer["result"]


def typing(case: Case, text: str) -> dict[str, str]:
    return where(case) | {"data": base64.b64encode(text.encode()).decode()}


def receive(websocket: WebSocketTestSession) -> Any:
    async def within() -> Any:
        with anyio.fail_after(WAIT):
            return await websocket._send_rx.receive()  # noqa: SLF001 - receive() has no time limit

    message = websocket.portal.call(within)
    return json.loads(message["text"])


class Watch:
    def __init__(self, websocket: WebSocketTestSession, case: Case) -> None:
        self.websocket = websocket
        websocket.send_json(request("kernel.terminals.watch", where(case), id=7))
        self.screen = b""
        self.output = b""
        self.rest: list[Any] = []
        while not self.screen:
            message = receive(websocket)
            if message.get("id") == 7:
                assert "error" not in message, message
            else:
                self._keep(message)

    def _keep(self, message: Any) -> None:
        assert message["method"] == OUTPUT
        params = message["params"]
        data = base64.b64decode(params["data"])
        if params["screen"]:
            self.screen = data
        else:
            self.output += data

    def until(self, wanted: str) -> str:
        while wanted not in self.output.decode("utf-8", "replace"):
            self._keep(receive(self.websocket))
        return self.output.decode("utf-8", "replace")

    def answer(self, id: int) -> Any:
        """The response to request `id`, keeping notifications that arrive first."""
        while (message := receive(self.websocket)).get("id") != id:
            self._keep(message)
        assert "error" not in message, message
        return message["result"]


def test_a_client_starts_a_terminal_types_a_command_and_reads_its_output(
    client: TestClient, case: Case
) -> None:
    started = call(
        client, "kernel.terminals.start", where(case) | {"command": case.command, "width": 100}
    )
    assert started == where(case) | {"alive": True, "width": 100, "height": 24}
    listed = call(client, "kernel.terminals.list", {})
    assert started in listed["terminals"]

    with client.websocket_connect("/api/v1/ws") as websocket:
        watch = Watch(websocket, case)
        call(client, "kernel.terminals.send", typing(case, case.typed))

        assert case.shown in watch.until(case.shown)


def test_a_client_that_watches_late_gets_the_screen_then_new_output(
    client: TestClient, case: Case
) -> None:
    call(client, "kernel.terminals.start", where(case) | {"command": case.command})
    with client.websocket_connect("/api/v1/ws") as early:
        watch = Watch(early, case)
        call(client, "kernel.terminals.send", typing(case, case.typed))
        watch.until(case.shown)

    with client.websocket_connect("/api/v1/ws") as late:
        watch = Watch(late, case)
        assert case.shown in watch.screen.decode()
        late.send_json(request("kernel.terminals.send", typing(case, "echo later\r"), id=8))
        watch.answer(8)

        assert "later" in watch.until("later")


def test_polish_letters_and_an_emoji_arrive_unchanged(client: TestClient, case: Case) -> None:
    call(client, "kernel.terminals.start", where(case) | {"command": ["cat"]})
    with client.websocket_connect("/api/v1/ws") as websocket:
        watch = Watch(websocket, case)
        call(client, "kernel.terminals.send", typing(case, f"{POLISH}\r"))

        assert POLISH in watch.until(POLISH)


def test_watching_needs_the_websocket(client: TestClient, case: Case) -> None:
    call(client, "kernel.terminals.start", where(case) | {"command": ["cat"]})
    answer = client.post("/api/v1", json=request("kernel.terminals.watch", where(case))).json()

    assert answer["error"]["code"] == NEEDS_WEBSOCKET

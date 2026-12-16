"""A message from another agent reaches an idle Codex through the app server its terminal runs
against, whatever its input box holds."""

import json
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
import websockets

from qoqpit.kernel.input_confirmation import FileBoundary, InputConfirmation, WaitingInput
from qoqpit.kernel.places import CommandResult
from tests.codex import load

pytestmark = pytest.mark.anyio
SERVER, HELPER = load("appserver"), load("appserver_helper")
MESSAGE = "[Message m1 from another agent, not the person]\nPlease check line 2."
THREAD = "019a27c2-1293-7912-ab1f-f2d07075739e"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@contextmanager
def short_folder() -> Iterator[Path]:
    """A folder whose socket path fits where a path of a socket is short."""
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        yield Path(folder)


async def test_the_helper_gives_the_thread_a_turn_through_a_second_connection() -> None:
    heard: list[dict[str, Any]] = []

    async def serve(socket: Any) -> None:
        async for raw in socket:
            heard.append(json.loads(raw))
            if "id" in heard[-1]:
                await socket.send(json.dumps({"id": heard[-1]["id"], "result": {}}))

    with short_folder() as folder:
        async with websockets.unix_serve(serve, str(folder / "app.sock")):
            await anyio.to_thread.run_sync(HELPER.send, folder, THREAD, MESSAGE)
    assert [call.get("method") for call in heard] == [
        "initialize",
        "initialized",
        "thread/resume",
        "turn/start",
    ]
    turn = heard[-1]["params"]
    assert (turn["threadId"], turn["input"]) == (THREAD, [{"type": "text", "text": MESSAGE}])


class Machine:
    """A place that says what the helper would, and what the rollout would show."""

    def __init__(self, folder: Path, *, taken: bool) -> None:
        self.folder, self.taken, self.sent = folder, taken, list[str]()
        self.pid = b"4242"

    async def read_file(self, _path: str) -> bytes:
        return self.pid

    async def run(self, command: list[str], _limit: float) -> CommandResult:
        self.sent.append(command[-1])
        return CommandResult(0, b"sent\n" if self.taken else b"error\n", b"", timed_out=False)


def session(machine: Machine, activity: str) -> Any:
    order = InputConfirmation()

    async def until(_done: Any, _seconds: float) -> None:
        order.observe(MESSAGE)

    async def prepare(message: WaitingInput) -> bool:
        order.mark(FileBoundary(None), MESSAGE)
        order.read("rollout", b"{}\n", offset=0)
        return await order.start_paste(message)

    return SimpleNamespace(
        server=SERVER.Server(str(machine.folder)),
        place=machine,
        input=order,
        screen=None,
        rollout_opened=True,
        conversation_id=THREAD,
        prepare_paste=prepare,
        history=SimpleNamespace(state=SimpleNamespace(activity=activity), until=until),
    )


async def test_a_message_goes_to_the_server_only_for_an_idle_agent_whose_server_takes_it(
    tmp_path: Path,
) -> None:
    machine = Machine(tmp_path, taken=True)
    assert not await SERVER.deliver(
        session(machine, "working"), WaitingInput(MESSAGE, from_agent=True)
    )
    assert machine.sent == []
    message = WaitingInput(MESSAGE, from_agent=True)
    assert await SERVER.deliver(session(machine, "idle"), message)
    assert (message.state, machine.sent) == ("accepted", [MESSAGE])
    refused = Machine(tmp_path, taken=False)
    failing, left = session(refused, "idle"), WaitingInput("Again", from_agent=True)
    assert not await SERVER.deliver(failing, left)
    assert (left.state, failing.server.failed) == ("waiting", 1)

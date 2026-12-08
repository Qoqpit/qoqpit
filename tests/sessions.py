"""Kernels with a test's harness and place, and the calls session tests make."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Capabilities
from qoqpit.kernel.places import PLACES
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace

IN_A_TERMINAL = Capabilities(terminal=True, resume=True, reports_state=True)
CHANGED = "kernel.sessions.changed"


@asynccontextmanager
async def running(
    data: Path | None, harness: FakeHarness, place: FakePlace
) -> AsyncIterator[Kernel]:
    """A kernel with the test's harness and place, running until the context ends."""
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", place)
    async with kernel.running():
        yield kernel


async def create(kernel: Kernel, **params: str) -> dict[str, Any]:
    params = {"harness": "fake", "place": "fake", "folder": "/work"} | params
    created: dict[str, Any] = await kernel.call("kernel.sessions.create", params)
    return created


def stored_command(data: Path, id: str) -> list[str]:
    """The command a session was last launched with, as its record keeps it."""
    sessions = json.loads((data / "sessions.json").read_text())["sessions"]
    command: list[str] = next(s for s in sessions if s["id"] == id)["launch"]["command"]
    return command


async def listed(kernel: Kernel) -> list[dict[str, Any]]:
    sessions: list[dict[str, Any]] = (await kernel.call("kernel.sessions.list"))["sessions"]
    return sessions


async def refusal(kernel: Kernel, method: str, params: dict[str, Any]) -> RpcError:
    with pytest.raises(RpcError) as raised:
        await kernel.call(method, params)
    return raised.value


def received(connection: Connection) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    while not connection.queue.empty():
        outgoing = connection.queue.get_nowait()
        texts = (outgoing,) if isinstance(outgoing, str) else outgoing
        assert isinstance(texts, tuple), "sessions send events, not a terminal's output"
        events.extend(json.loads(text)["params"] for text in texts)
    return events


Shown = tuple[str | None, str | None]


async def newest_reply(kernel: Kernel, id: str, expected: Shown) -> Shown:
    """The model and effort the session shows for its newest reply, once they are `expected`
    or ten seconds have passed."""
    shown = await model_and_effort(kernel, id)
    with anyio.move_on_after(10):
        while shown != expected:
            await anyio.sleep(0.05)
            shown = await model_and_effort(kernel, id)
    return shown


async def model_and_effort(kernel: Kernel, id: str) -> Shown:
    session = await kernel.call("kernel.sessions.get", {"id": id})
    return session["answered"], session["effort"]

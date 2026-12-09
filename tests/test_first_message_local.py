"""A session started in a kind of agent with a first message, with each built-in harness on
the local place, in the test's own tmux, with the stand-ins for Claude Code, Codex and
Copilot and a home of the test's own: the agent is given the message once it runs, the chat
shows it once as the person's, and a resume starts the agent again in the same kind
without giving it the message again."""

import sys
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES
from tests import test_answer_length_local
from tests.test_session_resume_local import quick

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform != "linux", reason="needs /proc"),
    pytest.mark.usefixtures("measure_plugin_launchers"),
]
# The kernel's data and the folder, with the three stand-ins first on the path.
machine = test_answer_length_local.machine
KIND = "helpful-assistant"
FIRST = "Prepare the release notes for the sidebar update."


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def shown(kernel: Kernel, id: str, count: int) -> list[tuple[str, str]]:
    """The conversation's messages, once it has `count` of them."""
    page: dict[str, Any] = {}
    with anyio.move_on_after(20):
        while True:
            page = await kernel.call("kernel.sessions.chat", {"id": id})
            messages = [
                (event["sender"]["kind"], event["text"])
                for event in page["events"]
                if event["kind"] == "message"
            ]
            if len(messages) >= count:
                return messages
            await anyio.sleep(0.1)
    session = await kernel.call("kernel.sessions.get", {"id": id})
    raise AssertionError((session["state"], session.get("reason"), page))


async def state(kernel: Kernel, id: str, wanted: str) -> dict[str, Any]:
    info: dict[str, Any]
    with anyio.fail_after(20):
        while (info := await kernel.call("kernel.sessions.get", {"id": id}))["state"] != wanted:  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.1)
    return info


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_a_kind_and_a_first_message_start_the_agent_and_a_resume_keeps_the_kind(
    machine: tuple[Path, Path], harness: str
) -> None:
    data, work = machine
    kernel = Kernel(data)
    async with kernel.running():
        quick(kernel)
        params = {
            "harness": harness,
            "place": "local",
            "folder": str(work),
            "kind": KIND,
            "message": FIRST,
        }
        session = await kernel.call("kernel.sessions.create", params)
        id = session["id"]
        told = await shown(kernel, id, 2)
        await state(kernel, id, "idle")
        started = await kernel.call("kernel.sessions.instructions", {"id": id})

        place = kernel.contributions.of(PLACES)["local"].implementation
        await place.end(session["terminal"])
        await state(kernel, id, "interrupted")
        resumed = await kernel.call("kernel.sessions.resume", {"id": id})
        await state(kernel, id, "idle")
        again = await kernel.call("kernel.sessions.instructions", {"id": id})
        await anyio.sleep(1)
        after = await shown(kernel, id, 2)
        await kernel.call("kernel.sessions.end", {"id": id})

    assert told[:2] == [("person", FIRST), ("agent", f"Echo: {FIRST}")]
    assert [text for sender, text in after if sender == "person"] == [FIRST]
    assert (session["kind"], resumed["kind"]) == (KIND, KIND)
    assert started["kind"] == again["kind"] == KIND
    assert started["text"] == again["text"]
    assert started["text"]

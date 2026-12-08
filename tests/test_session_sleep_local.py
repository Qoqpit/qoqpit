"""A session put to sleep and woken with each built-in harness's stand-in in a real local
tmux: sleeping ends its agent's terminal once the answer is in, a restart of the kernel
leaves it asleep, and a wake starts it again in its own conversation."""

from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from tests.chats import send
from tests.places import kernel_place, own_tmux
from tests.sessions import create
from tests.test_codex_local import call, chat, state
from tests.test_session_resume_local import prepared, quick, told_again

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli", "measure_plugin_launchers")]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def terminals(data: Path) -> list[str]:
    async with kernel_place(data) as place:
        return [terminal.name for terminal in await place.terminals() if terminal.alive]


@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_a_session_sleeps_after_its_answer_and_wakes_in_its_own_conversation(
    harness: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, data = prepared(harness, tmp_path, monkeypatch), tmp_path / "data"
    with own_tmux(data):
        kernel = Kernel(data)
        async with kernel.running():
            quick(kernel)
            session = await create(kernel, harness=harness, place="local", folder=str(work))
            id = session["id"]
            await send(kernel, id, "Hello")
            await chat(kernel, id, 2, messages_only=True)
            answered = await state(kernel, id, "idle")
            await call(kernel, "kernel.sessions.sleep", id=id)
            asleep = await state(kernel, id, "sleeping")
        left = await terminals(data)

        kernel = Kernel(data)
        async with kernel.running():
            quick(kernel)
            await anyio.sleep(1)
            restarted = await call(kernel, "kernel.sessions.get", id=id)
            await call(kernel, "kernel.sessions.wake", id=id)
            woken = await state(kernel, id, "idle")
            notices = await told_again(kernel, id)
            await send(kernel, id, "Again")
            told = await chat(kernel, id, 4, messages_only=True)
            await call(kernel, "kernel.sessions.end", id=id)
            await state(kernel, id, "ended")

    assert asleep["sleep"]["by"] == "person"
    assert session["terminal"] not in left
    assert restarted["state"] == "sleeping"
    assert woken["conversation"] == answered["conversation"] is not None
    assert notices == ["The agent was started again in this conversation."]
    assert told == [
        ("person", "Hello"),
        ("agent", "Echo: Hello"),
        ("person", "Again"),
        ("agent", "Echo: Again"),
    ]

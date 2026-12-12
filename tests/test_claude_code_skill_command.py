"""A skill run as a command, which Claude Code records in tags rather than as the words typed."""

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES
from tests.chats import chat, send
from tests.claude_code import load
from tests.sessions import create
from tests.test_claude_code_local import Machine, machine
from tests.test_codex_local import call, state
from tests.test_codex_local import chat as wait_for_chat

pytestmark = pytest.mark.anyio
__all__ = ["machine"]

skill_command = load("text").skill_command


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    ("content", "command"),
    [
        (
            "<command-message>crumbs:shorten</command-message>\n<command-name>/crumbs:shorten</command-name>",
            "/crumbs:shorten",
        ),
        (
            (
                "<command-message>run</command-message>\n<command-name>/run</command-name>\n"
                "<command-args>the app\nin dark mode </command-args>"
            ),
            "/run the app\nin dark mode",
        ),
        ("<command-name>/model</command-name>\n<command-message>model</command-message>", ""),
        ("Say <command-name>/run</command-name>", ""),
    ],
)
def test_a_skill_run_as_a_command_reads_as_typed(content: str, command: str) -> None:
    assert skill_command([content]) == command


async def until_taken(kernel: Kernel, id: str) -> None:
    with anyio.fail_after(10):
        while (await chat(kernel, id))["waiting"]:  # noqa: ASYNC110 - the kernel signals no event for the test
            await anyio.sleep(0.05)


@pytest.mark.parametrize("queued", [False, True])
async def test_a_skill_command_is_taken_from_the_queue_once_claude_code_runs_it(
    machine: Machine, *, queued: bool
) -> None:
    """Claude Code records a command it runs as tags, which are no words of the person's: the
    command still leaves the queue, typed at once or taken from Claude Code's own queue."""
    if queued:
        (machine.home / ".fixture-native-queue").touch()
    kernel = Kernel(machine.data)
    async with kernel.running():
        session = await create(
            kernel, harness="claude-code", place="local", folder=str(machine.work)
        )
        id, terminal = session["id"], session["terminal"]
        if queued:
            await send(kernel, id, "Hold the fixture turn")
            await state(kernel, id, "working")
            await wait_for_chat(kernel, id, 1, messages_only=True)
        sent = await send(kernel, id, "/fixture-skill short")
        assert sent["delivery"] == ("queued" if queued else "delivered")
        if queued:
            place = kernel.contributions.of(PLACES)["local"].implementation
            async with place.attach(terminal) as client:
                await client.send(b"\x1b[200~Release the fixture queue\x1b[201~\r")
        await until_taken(kernel, id)
        shown = await wait_for_chat(kernel, id, 3 if queued else 2, messages_only=True)
        assert ("person", "/fixture-skill short") in shown
        assert shown.count(("agent", "Skill done.")) == 1
        await call(kernel, "kernel.sessions.end", id=id)

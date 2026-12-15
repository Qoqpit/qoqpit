"""A message from another agent reaches an idle Claude Code through its channel, whatever its
input box holds, and the transcript's record of it is the message itself."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import NAMESPACE_DNS, uuid5

import anyio
import pytest

from qoqpit.kernel.input_confirmation import InputConfirmation, WaitingInput
from qoqpit.kernel.places import CommandResult
from tests.claude_code import load

pytestmark = pytest.mark.anyio
CHANNEL, TEXT = load("channel"), load("text")
WRAPPED = '<channel source="qoqpit" kind="agent_session">\n{}\n</channel>'
MESSAGE = "[Message m1 from another agent, not the person]\nPlease check line 2.\n\nThanks"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_a_channel_entry_of_the_transcript_is_the_message_and_not_a_notice() -> None:
    entry: dict[str, Any] = {
        "type": "user",
        "origin": {"kind": "channel", "server": "qoqpit"},
        "message": {"role": "user", "content": WRAPPED.format(MESSAGE)},
    }
    assert TEXT.user_notice(entry) is None
    parts, words, _ = TEXT.user_content(entry["message"]["content"])
    [event] = TEXT.user_events("id", parts, words, TEXT.moment(None), None)
    assert (event.kind, event.text) == ("person", MESSAGE)
    queued = {"type": "queue-operation", "operation": "enqueue", "content": WRAPPED.format(MESSAGE)}
    position = SimpleNamespace(path="t", offset=0)
    assert TEXT.enqueued(queued, position, uuid5(NAMESPACE_DNS, "x")).text == MESSAGE
    other = {"origin": {"kind": "channel", "server": "telegram"}}
    assert TEXT.user_notice(other) == "Claude Code started a turn."


class Machine:
    """A place that runs its commands here, and the transcript Claude Code would write."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.transcript = folder, folder / "transcript.jsonl"
        self.transcript.touch()

    async def run(self, command: list[str], _limit: float) -> CommandResult:
        done = await anyio.run_process(command, check=False)
        return CommandResult(done.returncode, done.stdout, done.stderr, timed_out=False)


def session(machine: Machine, activity: str) -> Any:
    """A session whose transcript shows each channel message once `until` is awaited."""
    order, inbox = InputConfirmation(), machine.folder / "inbox.jsonl"

    async def until(_done: Any, _seconds: float) -> None:
        offset = machine.transcript.stat().st_size
        for line in inbox.read_text().splitlines() if inbox.exists() else []:
            record = json.dumps({"type": "user", "content": json.loads(line)["text"]}).encode()
            machine.transcript.write_bytes(machine.transcript.read_bytes() + record + b"\n")
            order.read(str(machine.transcript), record + b"\n", offset=offset)
            order.observe(TEXT.person_text(json.loads(line)["text"]))

    command = ["claude", "--mcp-config", f"{machine.folder}/mcp.json", CHANNEL.FLAG, "x"]
    running = SimpleNamespace(launch=SimpleNamespace(command=command), terminal_input=None)
    return SimpleNamespace(
        channel=CHANNEL.Channel(running),
        place=machine,
        transcript=str(machine.transcript),
        input=order,
        timing=SimpleNamespace(read_timeout=5.0),
        history=SimpleNamespace(state=SimpleNamespace(activity=activity), until=until),
    )


async def test_a_message_goes_through_the_channel_only_to_an_idle_agent_whose_server_runs(
    tmp_path: Path,
) -> None:
    machine = Machine(tmp_path)
    (tmp_path / "channel-ready").touch()
    busy, idle = session(machine, "working"), session(machine, "idle")
    assert not await CHANNEL.deliver(busy, WaitingInput(MESSAGE, from_agent=True))
    assert not (tmp_path / "inbox.jsonl").exists()
    message = WaitingInput(MESSAGE, from_agent=True)
    assert await CHANNEL.deliver(idle, message)
    assert message.state == "accepted"
    assert json.loads((tmp_path / "inbox.jsonl").read_text())["text"] == MESSAGE
    (tmp_path / "channel-ready").unlink()
    closed, left = session(machine, "idle"), WaitingInput("Again", from_agent=True)
    assert not await CHANNEL.deliver(closed, left)
    assert (left.state, closed.channel.failed) == ("waiting", 1)


class Status:
    """A place whose `claude auth status` says `printed`."""

    def __init__(self, printed: dict[str, Any]) -> None:
        self.printed = printed

    async def run(self, _command: list[str], _limit: float) -> CommandResult:
        return CommandResult(1, json.dumps(self.printed).encode(), b"", timed_out=False)


@pytest.mark.parametrize(
    ("printed", "given", "loaded"),
    [
        ({"loggedIn": True, "apiProvider": "firstParty"}, [], True),
        ({"loggedIn": False, "apiProvider": "firstParty"}, [], False),
        ({"loggedIn": False, "apiProvider": "firstParty"}, ["CLAUDE_CODE_OAUTH_TOKEN"], True),
        ({"loggedIn": False, "apiProvider": "firstParty"}, ["CLAUDE_CODE_USE_BEDROCK"], False),
        ({"loggedIn": True, "apiProvider": "bedrock"}, [], False),
        ({"loggedIn": True}, [], False),
    ],
)
async def test_the_channel_is_loaded_only_with_a_first_party_login(
    printed: dict[str, Any], given: list[str], *, loaded: bool
) -> None:
    found = await CHANNEL.options(Status(printed), "/launch", given)
    assert (CHANNEL.FLAG in found) is loaded

"""Claude Code's channel from the cockpit, for a message from another agent to an idle agent.

The terminal's input box takes a message only when it is empty, and a draft there holds every
message behind it. A message pushed through a channel goes to the agent whatever the box
shows: `channel_server.py` runs as the agent's MCP server and hands each line the cockpit
appends to its inbox to the agent as a channel message, which its transcript records as the
person's text. The channel needs a first-party login and the agent's own question at the start,
which the plugin answers once, as for bypass permissions (`bypass.py`). A message the
transcript does not show within `WAIT` seconds goes the usual way, through the box, and after
`FAILURES` such messages the session leaves the channel alone."""

import json
import runpy
from collections.abc import Collection
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import Any

import anyio

import qoqpit.plugin_api as api
from qoqpit.plugin_api import InputUncertainError, Place, PlaceError, Running

BYPASS = runpy.run_path(str(Path(__file__).with_name("bypass.py")))
FILES = runpy.run_path(str(Path(__file__).with_name("launch_files.py")))
TEXT = runpy.run_path(str(Path(__file__).with_name("text.py")))
FLAG, SERVER = "--dangerously-load-development-channels", "server:qoqpit"
HEADING, LOCAL, EXIT = (
    "Loading development channels",
    "I am using this for local development",
    "Exit",
)
UP, ENTER = b"\x1b[A", b"\r"
TRIES, WAIT, FAILURES, LIMIT = 8, 15.0, 2, 60_000
LOGINS, CLOUD = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"), "CLAUDE_CODE_USE_"
PUSH = (
    "import os, sys\n"
    "if not os.path.exists(sys.argv[1] + '/channel-ready'):\n"
    "    print('closed')\n"
    "else:\n"
    "    with open(sys.argv[1] + '/inbox.jsonl', 'ab') as inbox:\n"
    "        inbox.write(sys.argv[2].encode() + b'\\n')\n"
    "    print('pushed')\n"
)
lines_of = BYPASS["lines_of"]
person_text = TEXT["person_text"]


async def options(place: Place, folder: str, given: Collection[str] = ()) -> list[str]:
    """What a launch gives Claude Code to load the channel, or nothing when the login is not a
    first-party one (the channel is not available with the others). `given` names the
    variables the launch will carry, as a token or key one that the place's own status does
    not see, so that a session in a container, signed in by one, gets the channel too."""
    carried = any(name in given for name in LOGINS) and not any(n.startswith(CLOUD) for n in given)
    with suppress(PlaceError, OSError, ValueError):
        found = await place.run(["claude", "auth", "status"], 20)
        status = json.loads(found.stdout)
        if status.get("apiProvider") == "firstParty" and (
            status.get("loggedIn") is True or carried
        ):
            return ["--mcp-config", f"{folder}/{FILES['MCP']}", FLAG, SERVER]
    return []


def marked(lines: list[str]) -> str | None:
    """For the question whether to load development channels, the choice marked; None for any
    other screen."""
    if HEADING not in " ".join(" ".join(lines).split()):
        return None
    choices = [found for line in lines if (found := BYPASS["CHOICE"].match(line))]
    named = sorted(found[2] for found in choices if found[2] in (LOCAL, EXIT))
    chosen = [found[2] for found in choices if found[1]]
    return chosen[0] if named == sorted([LOCAL, EXIT]) and len(chosen) == 1 else None


class Channel:
    def __init__(self, running: Running) -> None:
        command = list(running.launch.command)
        self.asks = FLAG in command
        """The session starts only once the question about the channel is answered."""
        self.folder = (
            str(PurePosixPath(command[command.index("--mcp-config") + 1]).parent)
            if "--mcp-config" in command
            else ""
        )
        self.order, self.keys, self.failed = running.terminal_input, 0, 0

    @property
    def usable(self) -> bool:
        return self.asks and self.failed < FAILURES

    async def answer(self, place: Place, terminal: str, screen: bytes) -> bool:
        """Accept the channel for this session when the screen shows the question, read again
        from a new view of the terminal, as `Bypass.answer` does; whether a key was sent."""
        if not self.asks or self.keys >= TRIES or (self.order and self.order.interacted):
            return False
        lines = lines_of(screen)
        if (choice := marked(lines)) is None:
            return False
        async with place.attach(terminal) as client:
            if lines_of(await client.read()) != lines or (self.order and self.order.interacted):
                return False
            self.keys += 1
            with suppress(InputUncertainError):  # the next screen says whether the key arrived
                await client.send(ENTER if choice == LOCAL else UP)
        return True

    async def push(self, place: Place, text: str) -> bool:
        """Append `text` to the inbox, when the server that reads it runs."""
        line = json.dumps({"text": text})
        with suppress(PlaceError, OSError):
            found = await place.run(["python3", "-I", "-c", PUSH, self.folder, line], 10)
            return found.exit_code == 0 and found.stdout.strip() == b"pushed"
        return False


async def deliver(session: Any, message: api.WaitingInput) -> bool:
    """Push `message` to the agent through the channel, and whether its transcript showed it.
    False leaves the message to be typed in the box."""
    channel: Channel = session.channel
    text = api.typed_text(message.text)
    if (
        not channel.usable
        or session.transcript is None
        or session.history.state.activity != "idle"
        or len(text.encode()) > LIMIT
    ):
        return False
    order, timeout = session.input, session.timing.read_timeout
    if not (
        await order.begin(session.place, session.transcript, person_text(text), timeout)
        and await order.start_paste(message)
    ):
        order.finish()
        return False
    with anyio.CancelScope(shield=True):
        pushed = await channel.push(session.place, text)
    if pushed:
        message.state = "accepted"
        await session.history.until(lambda: order.witness is not None, WAIT)
    if order.witness is None:
        channel.failed += 1
        await message.not_taken()
    order.finish()
    return message.state == "accepted"

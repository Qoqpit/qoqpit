"""Codex's own app server, for a message from another agent to an idle agent.

The terminal's input box takes a message only when it is empty, and a draft there holds every
message behind it. A new session therefore starts Codex's terminal against an app server of its
own, `codex --remote unix://<folder>/app.sock`, which `appserver_helper.py` runs beside it and
ends with it. A message from another session's agent, to an agent that is idle, is given to the
thread as a turn through a second connection, whatever the box holds; the terminal shows it as it
shows any turn. The rollout then names it as the person's text. A message the rollout does not
show within `WAIT` seconds is typed in the box as before, and after `FAILURES` such messages the
session leaves the server alone. A resume, a model source and a place without the options start
the terminal as always: `codex resume` refuses permission options on a server, and the agent's
tools take the server's environment, which only the terminal's launch carries.

The server is Codex's own and still experimental. Its options are the session's instructions
only, since the terminal sends the rest (model, effort, sandbox) with its own requests."""

import json
import runpy
from contextlib import suppress
from pathlib import Path
from typing import Any

import anyio

import qoqpit.plugin_api as api
from qoqpit.plugin_api import LaunchRequest, Place, PlaceError

HELPER, OPTIONS = "appserver_helper.py", "server.json"
toml_string = runpy.run_path(str(Path(__file__).with_name("terminal.py")))["toml_string"]
SOURCE = Path(__file__).with_name(HELPER).read_bytes()
# The shell starts the server, then becomes the terminal's Codex (`exec`), so that the pane's
# process is Codex and the helper can watch it by the shell's own number, `$$`. Where the
# server does not start, Codex runs on its own as it always did.
SCRIPT = (
    'f=$1; shift; python3 -I "$f/appserver_helper.py" serve "$f" $$'
    ' && exec codex --remote "unix://$f/app.sock" "$@"; exec codex --no-daemon "$@"'
)
WAIT, FAILURES, LIMIT = 15.0, 2, 60_000
PROGRAM, FOLDER = "codex", 4


async def command(
    place: Place, request: LaunchRequest, tail: list[str], instructions: str
) -> list[str] | None:
    """The command that starts Codex against a server of its own, or None where it is not
    to be: a resume, a model source, or a Codex that has no such server."""
    if request.resume is not None or request.source is not None:
        return None
    with suppress(PlaceError, OSError):
        asked = await place.run([PROGRAM, "--help"], 10)
        served = await place.run([PROGRAM, "app-server", "--help"], 10)
        if b"--remote" not in asked.stdout or b"unix://" not in served.stdout:
            return None
        options = (
            ["-c", f"developer_instructions={toml_string(instructions)}"] if instructions else []
        )
        files = {HELPER: SOURCE, OPTIONS: json.dumps(options).encode()}
        folder = await place.prepare(request.session, files)
        return ["sh", "-c", SCRIPT, PROGRAM, folder, *tail]
    return None


def folder_of(command: list[str]) -> str | None:
    """The folder of the server a command of `command()` starts, if it is one."""
    if len(command) > FOLDER and command[:FOLDER] == ["sh", "-c", SCRIPT, PROGRAM]:
        return command[FOLDER]
    return None


class Server:
    """The session's server: whether it can be used, and the number of its process."""

    def __init__(self, folder: str) -> None:
        self.folder = folder
        self.process: int | None = None
        self.failed = 0

    @property
    def usable(self) -> bool:
        return self.failed < FAILURES

    async def owner(self, place: Place, pane: int | None) -> int | None:
        """The process that holds the conversation's files: the server's, once it is known,
        else the terminal's own."""
        if self.process is None:
            with suppress(FileNotFoundError, PlaceError, OSError, ValueError):
                self.process = int((await place.read_file(f"{self.folder}/server.pid")).decode())
        return self.process or pane

    async def push(self, place: Place, thread: str, text: str) -> bool:
        """Give `text` to the thread as a turn, and whether the server took it."""
        with suppress(PlaceError, OSError):
            run = ["python3", "-I", f"{self.folder}/{HELPER}", "send", self.folder, thread, text]
            found = await place.run(run, 20)
            return found.exit_code == 0 and found.stdout.strip() == b"sent"
        return False


async def deliver(session: Any, message: api.WaitingInput) -> bool:
    """Give `message` to the agent through the server, and whether the rollout showed it.
    False leaves the message to be typed in the box."""
    server: Server | None = session.server
    text = api.typed_text(message.text)
    if (
        server is None
        or not server.usable
        or not session.rollout_opened
        or session.conversation_id is None
        or session.screen is not None
        or session.history.state.activity != "idle"
        or len(text.encode()) > LIMIT
    ):
        return False
    if await server.owner(session.place, None) is None:
        return False
    order = session.input
    if not await session.prepare_paste(message):
        order.finish()
        return False
    with anyio.CancelScope(shield=True):
        pushed = await server.push(session.place, session.conversation_id, text)
    if pushed:
        message.state = "accepted"
        await session.history.until(lambda: order.witness is not None, WAIT)
    if order.witness is None:
        server.failed += 1
        await message.not_taken()
    order.finish()
    return message.state == "accepted"

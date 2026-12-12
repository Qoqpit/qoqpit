"""Codex brought up to date before it starts, so that it never asks about an update in its
terminal. Codex installed globally by npm is updated by npm, as Codex's own `Update now` does,
and then started with its update check off; the session's chat says that the update runs and
how it ended. Codex installed otherwise starts as it is, and its own check stays on."""

import json
import time
from collections.abc import Awaitable, Callable, Sequence

import anyio

import qoqpit.plugin_api as api

PACKAGE = "@openai/codex"
CHECK_OFF = ("-c", "check_for_update_on_startup=false")
CHECKED_FOR = 30 * 60
"""Seconds a place's answer that Codex is up to date holds before it is asked again."""
LOOK, INSTALL = 30, 300
"""Seconds to find Codex and its newest version, and to install it."""
FIND = """
import json, os, shutil, subprocess
found = shutil.which("codex")
real = os.path.realpath(found) if found else ""
root = real.split("/node_modules/@openai/codex/")[0]
package = os.path.join(root, "node_modules", "@openai", "codex")
answer = {"npm": "/node_modules/@openai/codex/" in real}
if answer["npm"]:
    with open(os.path.join(package, "package.json")) as file:
        answer["installed"] = json.load(file).get("version")
    newest = subprocess.run(
        ["npm", "view", "@openai/codex", "version"], capture_output=True, text=True, timeout=20
    )
    answer["newest"] = newest.stdout.strip() if newest.returncode == 0 else None
print(json.dumps(answer))
"""
PARTS = 3
"""A release version's numbers: major, minor and patch."""
Tell = Callable[[str], Awaitable[None]] | None


def version(text: object) -> tuple[int, ...] | None:
    """A plain release version, such as 0.177.3, as numbers; None for anything else."""
    parts = str(text).split(".")
    return tuple(map(int, parts)) if len(parts) == PARTS and all(map(str.isdigit, parts)) else None


class Updates:
    """When each place last had the newest Codex, and one update at a time in each."""

    def __init__(self) -> None:
        self.current: dict[str, float] = {}
        self.locks: dict[str, anyio.Lock] = {}

    async def prepared(self, place: api.Place, tell: Tell) -> Sequence[str]:
        """The options Codex starts with once it is up to date, if npm keeps it."""
        async with self.locks.setdefault(place.name, anyio.Lock()):
            if time.monotonic() - self.current.get(place.name, -CHECKED_FOR) < CHECKED_FOR:
                return CHECK_OFF
            found = await place.run(["python3", "-I", "-c", FIND], LOOK)
            try:
                answer = json.loads(found.stdout) if found.exit_code == 0 else {}
            except ValueError:
                answer = {}
            if not answer.get("npm"):
                return ()
            installed, newest = answer.get("installed"), answer.get("newest")
            older = version(installed) or (0,)
            if (version(newest) or (0,)) > older:
                await update(place, tell, str(installed), str(newest))
            self.current[place.name] = time.monotonic()
            return CHECK_OFF


async def update(place: api.Place, tell: Tell, installed: str, newest: str) -> None:
    """Install `newest` with npm, saying in the chat that it runs and how it ended."""
    say = tell or none
    await say(f"Updating Codex from {installed} to {newest} before it starts.")
    began = time.monotonic()
    done = await place.run(["npm", "install", "-g", f"{PACKAGE}@{newest}"], INSTALL)
    took = round(time.monotonic() - began)
    if done.exit_code == 0:
        await say(f"Codex was updated to {newest} in {took} s.")
        return
    why = "it took too long" if done.timed_out else last_line(done.stderr) or "npm failed"
    await say(f"Codex could not be updated ({why}); it starts at {installed}.")


def last_line(output: bytes) -> str:
    lines = [line.strip() for line in output.decode(errors="replace").splitlines()]
    return next((line for line in reversed(lines) if line), "")[:200]


async def none(_text: str) -> None:
    return None

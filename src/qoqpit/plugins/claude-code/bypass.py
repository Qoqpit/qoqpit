"""Claude Code's question at the start whether to accept bypass permissions, which it asks a
session started in that mode before the session runs. The person chose the mode, so the plugin
accepts it for that session, as the Ona cockpit does: it moves the mark to `Yes, I accept` with
Down and presses Enter only once the screen shows it marked, so that a key a slow start lost is
sent again and Enter never lands on `No, exit`. Each key goes only to the whole question, read
twice alike, at most `TRIES` keys in all, and none once anybody has typed in the terminal."""

import itertools
import re
from collections.abc import Sequence
from contextlib import suppress

from qoqpit.plugin_api import InputUncertainError, Place, Running

CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
HEADING = "running in Bypass Permissions mode"
YES, NO = "Yes, I accept", "No, exit"
CHOICE = re.compile(r"^(\u276f\s*)?(?:\d+\.\s+)?(\S.*?)\s*$")
DOWN, ENTER = b"\x1b[B", b"\r"
TRIES = 8


def started_in_bypass(command: Sequence[str]) -> bool:
    words = list(command)
    pairs = itertools.pairwise(words)
    return any(pair == ("--permission-mode", "bypassPermissions") for pair in pairs)


def lines_of(screen: bytes) -> list[str]:
    rows = CODES.sub(b"", screen).decode(errors="replace").splitlines()
    return [line for row in rows if (line := row.strip(" │╭╮╰╯─").strip())]


def selection(lines: list[str]) -> bool | None:
    """For the question, its heading (wrapped or not) and both choices, one of them marked:
    whether `Yes, I accept` is marked; None for any other screen."""
    if HEADING not in " ".join(" ".join(lines).split()):
        return None
    choices = [found for line in lines if (found := CHOICE.match(line))]
    named = [found[2] for found in choices if found[2] in (YES, NO)]
    marked = [found[2] for found in choices if found[1]]
    if sorted(named) != sorted([YES, NO]) or len(marked) != 1 or marked[0] not in named:
        return None
    return marked[0] == YES


class Bypass:
    asks = True
    """The session starts only once the question is answered."""

    def __init__(self, running: Running) -> None:
        self.order = running.terminal_input
        self.keys = 0

    async def answer(self, place: Place, terminal: str, screen: bytes) -> bool:
        """Send the next key of the answer when the screen shows the question, read again from
        a new view of the terminal; whether it did."""
        if self.keys >= TRIES or (self.order is not None and self.order.interacted):
            return False
        lines = lines_of(screen)
        if (chosen := selection(lines)) is None:
            return False
        async with place.attach(terminal) as client:
            if lines_of(await client.read()) != lines or (self.order and self.order.interacted):
                return False
            self.keys += 1
            with suppress(InputUncertainError):  # the next screen says whether the key arrived
                await client.send(ENTER if chosen else DOWN)
        return True


class Untouched:
    """For a session started in another mode, whose screen is left as it is."""

    asks = False

    async def answer(self, _place: Place, _terminal: str, _screen: bytes) -> bool:
        return False


def bypass_for(running: Running) -> Bypass | Untouched:
    return Bypass(running) if started_in_bypass(running.launch.command) else Untouched()

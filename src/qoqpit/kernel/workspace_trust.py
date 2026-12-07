"""Answer a harness's native question whether to trust its folder once, during a consented
launch, only for the complete question about exactly the verified folder."""

import json
import re
from collections.abc import Callable, Mapping
from contextlib import nullcontext, suppress
from dataclasses import dataclass

import anyio

from qoqpit.kernel.harnesses import Running
from qoqpit.kernel.places import Attachment, JoinedScreen, Place, PlaceError

CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")


@dataclass(frozen=True)
class WorkspaceDialog:
    """How a harness asks whether to trust the folder it starts in."""

    shown: Callable[[list[str]], bool]
    """Whether the screen's plain lines show the question, complete or not."""
    selection: Callable[[list[str], str], bool | None]
    """For the complete question about exactly this folder: whether trust is selected."""
    scope: str
    """A Python script run as `python3 -I -c <scope> <pid> <folder>` that prints the
    terminal's working folder and its kind, `ordinary`, `scope` or `project`."""
    reasons: Mapping[str, str]
    """Why the question is left to the person, for the kinds `project`, `scope` and `unknown`."""
    review: str
    """What the person is told while the answer is under way or left to them."""
    move: bytes | None = None
    """The key that selects trust, when the question selects refusal first."""


def plain_lines(screen: bytes) -> list[str]:
    return [
        line
        for row in CODES.sub(b"", screen).decode(errors="replace").splitlines()
        if (line := row.strip())
    ]


async def scope(place: Place, dialog: WorkspaceDialog, pid: int, folder: str) -> tuple[str, str]:
    try:
        result = await place.run(["python3", "-I", "-c", dialog.scope, str(pid), folder], 2)
        if result.exit_code == 0 and not result.timed_out:
            folder, kind = json.loads(result.stdout)
            if isinstance(folder, str) and kind in ("ordinary", "scope", "project"):
                return folder, kind
    except (PlaceError, OSError, ValueError, TypeError):
        pass
    return "", "unknown"


class WorkspaceTrust:
    def __init__(self, running: Running, place: Place, dialog: WorkspaceDialog) -> None:
        self.place = place
        self.dialog = dialog
        self.folder = running.launch.folder
        self.order = running.terminal_input
        self.moved = False
        self.done = False

    async def look(self, terminal: str, pid: int, startup: Callable[[], bool]) -> str | None:
        """Read the terminal and answer the dialog; the reason it is left to the person, if so."""
        reason = None
        with anyio.move_on_after(4), suppress(PlaceError, OSError):
            async with self.place.attach(terminal) as attachment:
                reason = await self.consider(attachment, pid, startup)
        return reason

    async def consider(
        self, client: Attachment, pid: int | None, startup: Callable[[], bool]
    ) -> str | None:
        if self.done:
            return None
        async with self.order.lock if self.order else nullcontext():
            return await self._consider(client, pid, startup)

    async def _consider(
        self,
        client: Attachment,
        pid: int | None,
        startup: Callable[[], bool],
    ) -> str | None:
        reasons = self.dialog.reasons
        with anyio.move_on_after(3):
            lines = await self._lines(client)
            if not self.dialog.shown(lines):
                return None
            if pid is None:
                return reasons["unknown"]
            folder, kind = await scope(self.place, self.dialog, pid, self.folder)
            if kind != "ordinary":
                return reasons[kind]
            verified = await self._lines(client)
            selected = self.dialog.selection(verified, folder) if verified == lines else None
            if selected is None or not startup() or (self.order and self.order.interacted):
                return reasons["unknown"]
            move = self.dialog.move
            if selected and (self.moved or move is None):
                self.done = True
                await client.send(b"\r")
            elif not selected and not self.moved and move is not None:
                self.moved = True
                await client.send(move)
            return self.dialog.review
        return reasons["unknown"]

    async def _lines(self, client: Attachment) -> list[str]:
        raw = (
            await client.read_joined() if isinstance(client, JoinedScreen) else await client.read()
        )
        return plain_lines(raw)

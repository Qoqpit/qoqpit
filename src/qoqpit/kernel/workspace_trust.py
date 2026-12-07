"""Answer each native question a harness asks while it starts in a folder, such as whether to
trust it, once, during a consented launch, only for the complete question in the verified
folder."""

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
    """How a harness asks a question while it starts in a folder, such as whether to trust it."""

    shown: Callable[[list[str]], bool]
    """Whether the screen's plain lines show the question, complete or not."""
    selection: Callable[[list[str], str], bool | None]
    """For the complete question, about exactly this folder where it names one: whether the
    answer is selected."""
    scope: str
    """A Python script run as `python3 -I -c <scope> <pid> <folder>` that prints the
    terminal's working folder and its kind, `ordinary`, `scope` or `project`."""
    reasons: Mapping[str, str]
    """Why the question is left to the person, for the kinds `project`, `scope` and `unknown`."""
    review: str
    """What the person is told while the answer is under way or left to them."""
    move: bytes | None = None
    """The key that selects the answer, when the question selects another choice first."""
    scope_arguments: tuple[str, ...] = ()
    """More arguments for `scope`, after the folder."""


def plain_lines(screen: bytes) -> list[str]:
    return [
        line
        for row in CODES.sub(b"", screen).decode(errors="replace").splitlines()
        if (line := row.strip())
    ]


async def scope(place: Place, dialog: WorkspaceDialog, pid: int, folder: str) -> tuple[str, str]:
    try:
        command = ["python3", "-I", "-c", dialog.scope, str(pid), folder, *dialog.scope_arguments]
        result = await place.run(command, 2)
        if result.exit_code == 0 and not result.timed_out:
            folder, kind = json.loads(result.stdout)
            if isinstance(folder, str) and kind in ("ordinary", "scope", "project"):
                return folder, kind
    except (PlaceError, OSError, ValueError, TypeError):
        pass
    return "", "unknown"


class WorkspaceTrust:
    def __init__(self, running: Running, place: Place, *dialogs: WorkspaceDialog) -> None:
        self.place = place
        self.dialogs = dialogs
        self.folder = running.launch.folder
        self.order = running.terminal_input
        self.moved: set[int] = set()
        self.done: set[int] = set()

    async def look(self, terminal: str, pid: int, startup: Callable[[], bool]) -> str | None:
        """Read the terminal and answer a dialog; the reason it is left to the person, if so."""
        reason = None
        with anyio.move_on_after(4), suppress(PlaceError, OSError):
            async with self.place.attach(terminal) as attachment:
                reason = await self.consider(attachment, pid, startup)
        return reason

    async def consider(
        self, client: Attachment, pid: int | None, startup: Callable[[], bool]
    ) -> str | None:
        if len(self.done) == len(self.dialogs):
            return None
        async with self.order.lock if self.order else nullcontext():
            return await self._consider(client, pid, startup)

    async def _consider(
        self,
        client: Attachment,
        pid: int | None,
        startup: Callable[[], bool],
    ) -> str | None:
        reason = self.dialogs[0].reasons["unknown"]
        with anyio.move_on_after(3):
            lines = await self._lines(client)
            shown = (at for at, dialog in enumerate(self.dialogs) if dialog.shown(lines))
            if (at := next(shown, None)) is None or at in self.done:
                return None
            dialog = self.dialogs[at]
            reason = dialog.reasons["unknown"]
            if pid is None:
                return reason
            folder, kind = await scope(self.place, dialog, pid, self.folder)
            if kind != "ordinary":
                return dialog.reasons[kind]
            verified = await self._lines(client)
            selected = dialog.selection(verified, folder) if verified == lines else None
            if selected is None or not startup() or (self.order and self.order.interacted):
                return reason
            if selected and (at in self.moved or dialog.move is None):
                self.done.add(at)
                await client.send(b"\r")
            elif not selected and at not in self.moved and dialog.move is not None:
                self.moved.add(at)
                await client.send(dialog.move)
            return dialog.review
        return reason

    async def _lines(self, client: Attachment) -> list[str]:
        raw = (
            await client.read_joined() if isinstance(client, JoinedScreen) else await client.read()
        )
        return plain_lines(raw)

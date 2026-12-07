"""Answer the ordinary native workspace dialog once, during a consented launch."""

import json
from collections.abc import Callable
from contextlib import nullcontext, suppress
from pathlib import Path

import anyio

from qoqpit.plugin_api import Attachment, JoinedScreen, Place, PlaceError, Running

SCOPE = Path(__file__).with_name("workspace_scope.py").read_text(encoding="utf-8")
REVIEW = "Review workspace trust in the Claude Code terminal."
REASONS = {
    "project": "Project configuration can load permissions, hooks or helpers. " + REVIEW,
    "scope": "Claude Code may trust a wider workspace. " + REVIEW,
    "unknown": "The workspace scope or configuration could not be verified. " + REVIEW,
}
NO = "No, exit"
YES = "Yes, I trust this folder"
POINTER = "\u276f "
HEADING = "Accessing workspace:"
FOOTER = "Enter to confirm · Esc to cancel"
PLAIN_DIALOG = (
    "Quick safety check: Is this a project you created or one you trust? "
    "(Like your own code, a well-known open source project, or work from your team). "
    "If not, take a moment to review what's in this folder first. "
    "Claude Code'll be able to read, edit, and execute files here. Security guide"
)


async def scope(place: Place, pid: int, folder: str) -> tuple[str, str]:
    try:
        result = await place.run(["python3", "-I", "-c", SCOPE, str(pid), folder], 2)
        if result.exit_code == 0 and not result.timed_out:
            folder, kind = json.loads(result.stdout)
            if isinstance(folder, str) and kind in ("ordinary", "scope", "project"):
                return folder, kind
    except (PlaceError, OSError, ValueError, TypeError):
        pass
    return "", "unknown"


def selection(lines: list[str], folder: str) -> bool | None:
    """Only recognize the complete native dialog that contains the verified path."""
    match lines:
        case [_, _, shown, *body, no, yes, footer] if shown == folder and footer == FOOTER:
            if " ".join(body) == PLAIN_DIALOG:
                if (no, yes) == (POINTER + NO, YES):
                    return False
                if (no, yes) == (NO, POINTER + YES):
                    return True
    return None


def workspace_dialog(lines: list[str]) -> bool:
    match lines:
        case [rule, heading, *_] if heading == HEADING and set(rule) == {"─"}:
            return True
    return False


class WorkspaceTrust:
    def __init__(self, running: Running, place: Place, plain: Callable[[bytes], list[str]]) -> None:
        self.place = place
        self.folder = running.launch.folder
        self.order = running.terminal_input
        self.plain = plain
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
        with anyio.move_on_after(3):
            lines = await self._lines(client)
            if not workspace_dialog(lines):
                return None
            if pid is None:
                return REASONS["unknown"]
            folder, kind = await scope(self.place, pid, self.folder)
            if kind != "ordinary":
                return REASONS[kind]
            verified = await self._lines(client)
            selected = selection(verified, folder) if verified == lines else None
            if selected is None or not startup() or (self.order and self.order.interacted):
                return REASONS["unknown"]
            if selected and self.moved:
                self.done = True
                await client.send(b"\r")
            elif not selected and not self.moved:
                self.moved = True
                await client.send(b"\x1b[B")
            return REVIEW
        return REASONS["unknown"]

    async def _lines(self, client: Attachment) -> list[str]:
        raw = (
            await client.read_joined() if isinstance(client, JoinedScreen) else await client.read()
        )
        return self.plain(raw)

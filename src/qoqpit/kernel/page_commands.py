"""The page command of agents (Task 149): what the person may ask their agent in words about
their page, done with `kernel.pages.command` as the session the message key names.

Showing a session, a view of a session, a note or a Settings page, opening a plain terminal
beside the session, and the text size and voice of a device are moves of the pages that
belong to the agent's own session (`pages.py`), and only those; a move no page took fails
and says why, and nothing is reported as done that was not. The theme, the voice's switch
and its speed are the kernel's settings, changed as Settings changes them, which every page
follows. The only session the command changes is the agent's own, by renaming it: it ends,
types into and changes no other.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from pydantic import JsonValue

from qoqpit.kernel.api.table import REFUSED, Namespace, RpcError
from qoqpit.kernel.appearance import SIZES, THEME
from qoqpit.kernel.note_showing import SHOW, held
from qoqpit.kernel.notes import Notes
from qoqpit.kernel.page_command_records import (
    AUTOMATIC,
    SETTINGS_PAGES,
    VIEWS,
    VOICE_SWITCH,
    PageCommand,
    PageDone,
    PageOp,
    PageOperation,
    PageOperations,
    PageOperationsAsk,
)
from qoqpit.kernel.pages import Pages
from qoqpit.kernel.session_records import SessionRecord, refused
from qoqpit.kernel.settings import Settings
from qoqpit.kernel.voice import RATES

NAME = 200
"""Characters of a session's name, at most."""
LISTED = 30
"""Sessions or notes named in a refusal, at most."""
NOTHING_CHANGED = "Nothing changed."
NOTHING_OPENED = "Nothing was opened."
THEMES = [str(theme) for theme in THEME.choices or ()]
SPEEDS = [f"{rate:g}" for rate in RATES]
TEXT_SIZES = [str(size) for size in SIZES]
Doing = Callable[[SessionRecord, str], Awaitable[PageDone]]
"""What an operation does for the agent's session with the value it was given."""


@dataclass
class PageCommands:
    notes: Notes
    pages: Pages

    @property
    def settings(self) -> Settings:
        return self.notes.messages.settings

    def operations(self, me: SessionRecord) -> PageOperations:
        """The operations, each with the values it takes now."""
        sessions = [record.name for record in self._open_sessions()]
        notes = [info.title for info in self.notes.listed(me.id)]

        def op(name: PageOp, usage: str, about: str, values: list[str]) -> PageOperation:
            return PageOperation(name=name, usage=usage, about=about, values=values)

        return PageOperations(
            operations=[
                op("session", "session <session>", "Show a session.", sessions),
                op(
                    "view",
                    f"view {'|'.join(VIEWS)} [<session>]",
                    "Show a view of this session, or of the session named after it: its chat, "
                    "its terminal, both side by side, or its chat with a note.",
                    list(VIEWS),
                ),
                op(
                    "note",
                    "note <title>",
                    "Show a note this session holds beside the chat, or once the session is next "
                    "shown when no page shows it now.",
                    notes,
                ),
                op(
                    "settings",
                    "settings <page>",
                    "Open Settings on a page; a plugin's settings are on a page named after it.",
                    [*SETTINGS_PAGES, "<a plugin's name>"],
                ),
                op("theme", f"theme {'|'.join(THEMES)}", "Set the theme.", THEMES),
                op(
                    "text-size",
                    "text-size <size>",
                    "Set the text size in pixels on the devices of this session's pages.",
                    TEXT_SIZES,
                ),
                op(
                    "voice",
                    f"voice {'|'.join(VOICE_SWITCH)}|{AUTOMATIC}|<voice>",
                    "Switch the voice on or off, or choose the voice that reads answers on the "
                    "devices of this session's pages, by its name, or the automatic one.",
                    [*VOICE_SWITCH, AUTOMATIC, "<a voice of the person's device>"],
                ),
                op("speed", "speed <speed>", "Set how fast answers are read.", SPEEDS),
                op(
                    "terminal",
                    "terminal",
                    "Open a plain terminal beside this session, in its folder, and show it in "
                    "the terminal view.",
                    [],
                ),
                op("rename", "rename <new name>", "Rename this session.", ["<new name>"]),
            ]
        )

    async def run(self, params: PageCommand) -> PageDone:
        me = await self.notes.messages.sender(params.key)
        if params.session is not None and params.op != "view":
            raise refused("only view takes a session besides its value")
        value = (params.value or "").strip()
        if params.op != "terminal" and not value:
            usage = next(o.usage for o in self.operations(me).operations if o.name == params.op)
            raise refused(f"say what to {params.op}: {usage}")
        if params.op == "view":
            return await self._view(me, value, params.session)
        return await self._doing()[params.op](me, value)

    def _doing(self) -> dict[PageOp, Doing]:
        """What each operation but `view`, which takes a session too, does with its value."""
        return {
            "session": self._show,
            "note": self._note,
            "settings": self._settings,
            "theme": self._theme,
            "speed": self._speed,
            "text-size": self._text_size,
            "voice": self._voice,
            "terminal": self._terminal,
            "rename": self._rename,
        }

    async def _show(self, me: SessionRecord, wanted: str) -> PageDone:
        target = self._session(wanted)
        return await self._move(me, "session", {"session": target.id, "name": target.name})

    async def _settings(self, me: SessionRecord, page: str) -> PageDone:
        return await self._move(me, "settings", {"page": page})

    async def _theme(self, _me: SessionRecord, value: str) -> PageDone:
        theme = _choice(value, THEMES)
        return await self._set("kernel.theme", theme, f"The theme is now {theme}")

    async def _speed(self, _me: SessionRecord, value: str) -> PageDone:
        speed = _choice(value, SPEEDS)
        said = f"Answers are now read at {speed}\N{MULTIPLICATION SIGN}"
        return await self._set("kernel.voiceRate", float(speed), said)

    async def _text_size(self, me: SessionRecord, value: str) -> PageDone:
        size = int(_choice(value, TEXT_SIZES))
        return await self._move(me, "textSize", {"size": size})

    async def _terminal(self, me: SessionRecord, _value: str) -> PageDone:
        return await self._move(me, "terminal", {}, nothing=NOTHING_OPENED, one=True)

    def _open_sessions(self) -> list[SessionRecord]:
        records = self.notes.sessions.records.values()
        return [record for record in records if record.ended is None]

    def _session(self, wanted: str) -> SessionRecord:
        """The session not ended with the id, the name or, when one alone has them, words of
        the name; refused with the sessions there are otherwise."""
        sessions = self._open_sessions()
        plain = wanted.casefold()
        for found in (
            [record for record in sessions if record.id == wanted],
            [record for record in sessions if record.name.strip().casefold() == plain],
            [record for record in sessions if plain in record.name.casefold()],
        ):
            if len(found) == 1:
                return found[0]
            if found:
                names = ", ".join(f"{record.name} ({record.id})" for record in found[:LISTED])
                raise refused(f"more than one session is named so: {names}")
        names = ", ".join(record.name for record in sessions[:LISTED]) or "none"
        raise refused(f"there is no session named {wanted!r}; there are: {names}")

    async def _view(self, me: SessionRecord, view: str, session: str | None) -> PageDone:
        view = _choice(view, VIEWS)
        target = me if session is None or not session.strip() else self._session(session.strip())
        args: dict[str, JsonValue] = {"view": view, "session": target.id, "name": target.name}
        return await self._move(me, "view", args)

    async def _note(self, me: SessionRecord, wanted: str) -> PageDone:
        """Open a note the session holds, as `kernel.notes.open` does: kept for the session
        when no page shows it."""
        note = held(self.notes, me.id, wanted)
        args: dict[str, JsonValue] = {"note": note.id, "title": note.title}
        moved = await self.pages.move(me.id, SHOW, args, keep=True)
        if moved.kept:
            said = f"No page shows {me.name} now; {note.title!r} opens when it is next opened."
            return PageDone(said=said, pages=0, kept=True)
        return PageDone(said=_said(moved.said, moved.pages), pages=moved.pages)

    async def _voice(self, me: SessionRecord, value: str) -> PageDone:
        if value.casefold() in VOICE_SWITCH:
            switch = value.casefold()
            return await self._set("kernel.voice", switch == "on", f"The voice is now {switch}")
        voice = "" if value.casefold() == AUTOMATIC else value
        return await self._move(me, "voice", {"voice": voice})

    async def _set(self, key: str, value: JsonValue, said: str) -> PageDone:
        """Change the kernel's setting as Settings does; every page follows it."""
        await self.settings.write(key, value)
        return PageDone(said=f"{said} on every page.", pages=0)

    async def _rename(self, me: SessionRecord, name: str) -> PageDone:
        if "\n" in name or len(name) > NAME:
            raise refused(f"a session's name is one line of at most {NAME} characters")
        await self.notes.sessions.rename(me.id, name)
        return PageDone(said=f"This session is now called {name!r}.", pages=0)

    async def _move(
        self,
        me: SessionRecord,
        op: str,
        args: dict[str, JsonValue],
        *,
        nothing: str = NOTHING_CHANGED,
        one: bool = False,
    ) -> PageDone:
        """Move the pages of the agent's session; refused, with what was not done, when no
        page of it is open or none took the move."""
        if not self.pages.belonging(me.id):
            reason = f"No page accepted the move. No page shows {me.name} now. {nothing}"
            raise refused(reason, session=me.id)
        try:
            moved = await self.pages.move(me.id, op, args, one=one)
        except RpcError as error:
            if error.code != REFUSED:
                raise
            why = str(error.data["reason"]).removeprefix("no page took it: ").rstrip(".")
            raise refused(f"No page accepted the move: {why}. {nothing}", session=me.id) from None
        return PageDone(said=_said(moved.said, moved.pages), pages=moved.pages)


def _choice(value: str, choices: Sequence[str]) -> str:
    """The choice the value names, ignoring case; refused with the choices otherwise."""
    found = next((choice for choice in choices if choice.casefold() == value.casefold()), None)
    if found is None:
        raise refused(f"{value!r} is not one of: {', '.join(choices)}")
    return found


def _said(said: list[str], pages: int) -> str:
    first = said[0] if said else "Done."
    return first if pages == 1 else f"{first} ({pages} pages took it.)"


def declare(kernel: Namespace, commands: PageCommands) -> None:
    @kernel.method("pages.command")
    async def command(params: PageCommand) -> PageDone:
        """Do what the agent of the session the key names was asked about the person's page:
        show a session, a view, a note or a Settings page, open a plain terminal beside the
        session, set the theme, the text size, the voice or its speed, or rename the session.

        A move reaches only the pages of the agent's own session, those that show it and
        those it moved last, and is refused, with nothing done, when no page took it; a note
        is kept for the session when no page shows it. The theme, the voice's switch and its
        speed change as Settings changes them, on every page. No other session is changed.
        """
        return await commands.run(params)

    @kernel.method("pages.commands")
    async def operations(params: PageOperationsAsk) -> PageOperations:
        """The operations of the page command, each with its usage and the values it takes
        now for the session the key names: the sessions, its notes, the Settings pages, the
        themes, sizes and speeds."""
        return commands.operations(await commands.notes.messages.sender(params.key))

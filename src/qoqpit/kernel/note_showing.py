"""An agent shows a note its session holds on the pages of its session and points at a part
of it (Task 144): `kernel.notes.open`, `kernel.notes.point` and `kernel.notes.clearPoint`,
moves of the pages (`pages.py`). A note shown while no page of the session is open is
kept for the session and opens when the session is next opened, once."""

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel, Namespace
from qoqpit.kernel.note_records import Note
from qoqpit.kernel.notes import Notes
from qoqpit.kernel.pages import SAID, Pages
from qoqpit.kernel.session_records import refused

SHOW = "note"
POINT = "notePoint"
CLEAR = "noteClear"


class NoteOpen(ApiModel):
    key: str
    """The message key of the session whose agent shows the note."""
    note: str = Field(min_length=1)
    """The note's id or title, among the notes the session holds."""


class NotePoint(ApiModel):
    key: str
    part: str = Field(min_length=1, max_length=SAID)
    """A heading's or an element's id as `#id`, a heading's words, or a short quote of the
    part's text."""
    note: str | None = None
    """The note the page must show, by its id or title; without it, the one it shows."""


class NoteUnpoint(ApiModel):
    key: str


class NoteOpened(ApiModel):
    id: str
    title: str
    pages: int
    """How many pages show it now; 0 when it was kept."""
    kept: bool
    """No page shows the session now: the note opens when the session is next opened."""
    said: str


class NotePointed(ApiModel):
    pages: int
    """How many pages framed the part, or took the frame away."""
    said: str


def held(notes: Notes, session: str, wanted: str) -> Note:
    """The note the session holds by its id, its title or, when one alone has them, words
    of its title; refused with the notes it holds otherwise."""
    mine = [notes.notes[info.id] for info in notes.listed(session)]
    plain = wanted.strip().casefold()
    if not plain:
        raise refused("name the note by its id or title")
    for found in (
        [note for note in mine if note.id == wanted.strip()],
        [note for note in mine if note.title.strip().casefold() == plain],
        [note for note in mine if plain in note.title.casefold()],
    ):
        if len(found) == 1:
            return found[0]
        if found:
            ids = ", ".join(f"{note.id} ({note.title})" for note in found)
            raise refused(f"more than one note this session holds is named so: {ids}")
    other = next((n for n in notes.notes.values() if wanted.strip() in (n.id, n.title)), None)
    if other is not None:
        raise refused(f"this session does not hold the note {other.title!r}", id=other.id)
    titles = ", ".join(repr(note.title) for note in mine) or "none"
    raise refused(f"this session holds no note named {wanted!r}; it holds: {titles}")


def declare(kernel: Namespace, notes: Notes, pages: Pages) -> None:
    @kernel.method("notes.open")
    async def open_note(params: NoteOpen) -> NoteOpened:
        """Open a note the session the key names holds beside its chat on the pages that
        show that session, and only those the person has not moved elsewhere since.

        With no such page open, the note is kept for the session and opens the next time a
        page shows it, once (`kept`). Refused, and nothing moves, for a note the session
        does not hold and when every page refused it, with their reasons.
        """
        session = (await notes.messages.sender(params.key)).id
        note = held(notes, session, params.note)
        args = {"note": note.id, "title": note.title}
        moved = await pages.move(session, SHOW, args, keep=True)
        if moved.kept:
            said = f"no page shows this session now; {note.title!r} opens when it is next opened"
        else:
            said = f"{note.title!r} is open beside the chat on {_pages(moved.pages)}"
        kept = moved.kept
        return NoteOpened(id=note.id, title=note.title, pages=moved.pages, kept=kept, said=said)

    @kernel.method("notes.point")
    async def point(params: NotePoint) -> NotePointed:
        """Point at a part of the note shown beside the chat on the pages of the session the
        key names: each scrolls it into view and frames it, a heading with its whole
        section, until the agent's answer has ended, the next point or clear, the person's
        own scroll or click in the note, or a new version of the note.

        Refused, and nothing moves, with no page of the session open, for a note the
        session does not hold, and when every page refused it: it shows another note, or
        nothing in the note matches the part.
        """
        session = (await notes.messages.sender(params.key)).id
        note = None if params.note is None else held(notes, session, params.note).id
        moved = await pages.move(session, POINT, {"part": params.part.strip(), "note": note})
        return NotePointed(pages=moved.pages, said=moved.said[0])

    @kernel.method("notes.clearPoint")
    async def clear(params: NoteUnpoint) -> NotePointed:
        """Take the frame of the last point away on the pages of the session the key
        names; refused with no page of the session open."""
        session = (await notes.messages.sender(params.key)).id
        moved = await pages.move(session, CLEAR, {})
        return NotePointed(pages=moved.pages, said=moved.said[0])


def _pages(count: int) -> str:
    return "1 page" if count == 1 else f"{count} pages"

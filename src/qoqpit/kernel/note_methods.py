"""The public API of notes: `kernel.notes.*` and their events."""

from qoqpit.kernel.api.table import Namespace
from qoqpit.kernel.note_records import (
    Note,
    NoteChanged,
    NoteCreate,
    NoteHolding,
    NoteList,
    NoteQuery,
    NoteRead,
    NoteRef,
    NoteRemoved,
    NoteRename,
    NoteVersionInfo,
    NoteVersions,
    NoteWrite,
)
from qoqpit.kernel.notes import Notes


def declare(kernel: Namespace, notes: Notes) -> None:
    kernel.topic(
        "notes.changed",
        NoteChanged,
        "A note was created, written, renamed, or attached to or detached from a session; "
        "the note without its content, which kernel.notes.get reads.",
    )
    kernel.topic("notes.removed", NoteRemoved, "A note was deleted.")

    @kernel.method("notes.list")
    async def list_notes(params: NoteQuery) -> NoteList:
        """Every note, or those a session holds, without their content, the oldest first."""
        return NoteList(notes=notes.listed(params.session))

    @kernel.method("notes.get")
    async def get(params: NoteRead) -> Note:
        """A note with its content and the version a write of it must name; or an earlier
        version of it, while that is kept."""
        return await notes.read(params.id, params.version)

    @kernel.method("notes.versions")
    async def versions(params: NoteRef) -> NoteVersions:
        """The kept versions of a note, the oldest first, without their content."""
        kept = await notes.versions(params.id)
        found = [NoteVersionInfo.model_validate(v.model_dump(exclude={"content"})) for v in kept]
        return NoteVersions(versions=found)

    @kernel.method("notes.create", finish_on_disconnect=True)
    async def create(params: NoteCreate) -> Note:
        """Create a note at version 1, held by the session the key names and by `session`.

        Refused when the content holds what a note may not: an element outside the safe
        subset, such as a script, an event handler, or a resource from outside the note,
        such as an outside image; the reason names each.
        """
        return await notes.create(
            params.title, params.content, params.key, params.session, params.id
        )

    @kernel.method("notes.write", finish_on_disconnect=True)
    async def write(params: NoteWrite) -> Note:
        """Write a new version of a note, based on version `base`.

        Refused, and the note left as it is, when it is no longer at that version, when the
        content holds what a note may not, and when the session the key names does not
        hold the note while one of its holders is kept.
        """
        return await notes.write(params.id, params.content, params.base, params.title, params.key)

    @kernel.method("notes.rename", finish_on_disconnect=True)
    async def rename(params: NoteRename) -> Note:
        """Give a note another title; its content and version stay."""
        return await notes.rename(params.id, params.title)

    @kernel.method("notes.attach", finish_on_disconnect=True)
    async def attach(params: NoteHolding) -> Note:
        """Let one more session hold a note: it is listed for that session too."""
        return await notes.attach(params.id, params.session)

    @kernel.method("notes.detach", finish_on_disconnect=True)
    async def detach(params: NoteHolding) -> Note:
        """Take a note from a session; the other sessions that hold it keep it."""
        return await notes.detach(params.id, params.session)

    @kernel.method("notes.delete", finish_on_disconnect=True)
    async def delete(params: NoteRef) -> None:
        """Delete a note with its versions."""
        await notes.delete(params.id)

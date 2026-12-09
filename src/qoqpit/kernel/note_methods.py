"""The public API of notes: `kernel.notes.*` and their events."""

from qoqpit.kernel.api.table import Namespace, NoParams
from qoqpit.kernel.item_groups import GroupChange, GroupMove, GroupRef
from qoqpit.kernel.note_groups import GroupCreate, NoteGroup, NoteGroups, NoteGroupStore, NotePlace
from qoqpit.kernel.note_pdf import NotePdf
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
    NoteRestore,
    NoteVersionInfo,
    NoteVersions,
    NoteWrite,
)
from qoqpit.kernel.note_showing import declare as declare_showing
from qoqpit.kernel.notes import Notes
from qoqpit.kernel.pages import Pages


def declare(kernel: Namespace, notes: Notes, pages: Pages) -> None:
    declare_groups(kernel, notes.groups)
    declare_versions(kernel, notes)
    declare_showing(kernel, notes, pages)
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

    @kernel.method("notes.create", finish_on_disconnect=True)
    async def create(params: NoteCreate) -> Note:
        """Create a note at version 1, held by the session the key names and by `session`.
        The agent of `session` is told it holds the note, unless its session created it.

        Refused when the content holds what a note may not: an element outside the safe
        subset, such as a script, an event handler, or a resource from outside the note,
        such as an outside image; the reason names each.
        """
        return await notes.create(params)

    @kernel.method("notes.write", finish_on_disconnect=True)
    async def write(params: NoteWrite) -> Note:
        """Write a new version of a note, based on version `base`.

        Refused, and the note left as it is, when it is no longer at that version, when the
        content holds what a note may not, and when the session the key names does not
        hold the note while one of its holders is kept. Every other session that holds the
        note and is not ended is told, as the kernel's words, who wrote which version: at
        most once a minute, with the newest version, and a sleeping one once it wakes.
        """
        return await notes.write(params)

    @kernel.method("notes.rename", finish_on_disconnect=True)
    async def rename(params: NoteRename) -> Note:
        """Give a note another title; its content and version stay."""
        return await notes.rename(params.id, params.title)

    @kernel.method("notes.attach", finish_on_disconnect=True)
    async def attach(params: NoteHolding) -> Note:
        """Let one more session hold a note: it is listed for that session too, and the
        session's agent is told, once."""
        return await notes.attach(params.id, params.session)

    @kernel.method("notes.detach", finish_on_disconnect=True)
    async def detach(params: NoteHolding) -> Note:
        """Take a note from a session, whose agent is told, once; the other sessions that
        hold it keep it."""
        return await notes.detach(params.id, params.session)

    @kernel.method("notes.delete", finish_on_disconnect=True)
    async def delete(params: NoteRef) -> None:
        """Delete a note with its versions."""
        await notes.delete(params.id)


def declare_versions(kernel: Namespace, notes: Notes) -> None:
    @kernel.method("notes.pdf")
    async def pdf(params: NoteRead) -> NotePdf:
        """A note, or a kept earlier version of it, as a PDF made on the kernel's computer
        by a Chromium-family browser found there, with nothing sent elsewhere: A4, the light
        theme, the note style without change marks, under its title and the date of its
        version, named after its title. Refused with the reason when it cannot be made."""
        return await notes.pdf(params.id, params.version)

    @kernel.method("notes.versions")
    async def versions(params: NoteRef) -> NoteVersions:
        """The kept versions of a note, the oldest first, without their content."""
        kept = await notes.versions(params.id)
        found = [NoteVersionInfo.model_validate(v.model_dump(exclude={"content"})) for v in kept]
        return NoteVersions(versions=found)

    @kernel.method("notes.restore", finish_on_disconnect=True)
    async def restore(params: NoteRestore) -> Note:
        """Make a kept earlier version's content the newest version of a note, written by
        the person; its title stays. It removes no version, though like every write it may
        push the oldest out of the last 20 kept.

        Refused, and the note left as it is, when it is no longer at version `base`, the
        one the person saw as current, or when the version is not kept. Every session that
        holds the note is told, as after a write.
        """
        return await notes.restore(params.id, params.version, params.base)


def declare_groups(kernel: Namespace, groups: NoteGroupStore) -> None:
    kernel.topic(
        "noteGroups.changed",
        NoteGroups,
        "The groups of notes were changed: every group with its notes, and the notes in none.",
    )

    @kernel.method("noteGroups.list")
    async def list_groups(_params: NoParams) -> NoteGroups:
        """The groups of notes in the person's order, each with its notes newest change
        first, and the notes in no group, newest change first."""
        return groups.arranged()

    @kernel.method("noteGroups.create", finish_on_disconnect=True)
    async def create(params: GroupCreate) -> NoteGroup:
        """Make a group, with the notes named taken from the groups they were in."""
        return await groups.create(params.name, params.notes, params.before)

    @kernel.method("noteGroups.change", finish_on_disconnect=True)
    async def change(params: GroupChange) -> NoteGroup:
        """Rename a group, or fold or unfold it."""
        return await groups.change(params.id, name=params.name, opened=params.open)

    @kernel.method("noteGroups.move", finish_on_disconnect=True)
    async def move(params: GroupMove) -> None:
        """Move a group before another, or after the last."""
        await groups.move(params.id, params.before)

    @kernel.method("noteGroups.dissolve", finish_on_disconnect=True)
    async def dissolve(params: GroupRef) -> None:
        """Remove a group; its notes stay, in no group."""
        await groups.dissolve(params.id)

    @kernel.method("noteGroups.place", finish_on_disconnect=True)
    async def place(params: NotePlace) -> None:
        """Put a note into a group, out of the one it was in, or into none."""
        await groups.place(params.note, params.group)

"""Notes that agents write and the person reads beside the chat.

A note is one page of HTML that its writer rewrites as a whole. Every write names the
version it is based on, the one its writer read, and is refused when the note has moved on
since, so that no writer destroys a change it has not seen; the check and the write that
keeps the new version are one step under one lock, whoever writes. An agent writes as the
session its message key names (Task 12), and a session writes only the notes it holds,
unless none of the sessions that hold one is still kept. The person writes with no key,
as the person. Every other session that holds the note is told of a write, and a session
of a note attached to it or detached from it (`note_notices`). Each note is kept in a file
of its own, read once when the kernel starts, so that a list reads no file, and its last
versions with it.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import anyio
import anyio.to_thread

from qoqpit.kernel import note_records
from qoqpit.kernel.answer_lengths import RULES as ANSWER_LENGTH_RULES
from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.appearance import NOTE_TEXT_SIZE
from qoqpit.kernel.data import DataWriter
from qoqpit.kernel.message_envelopes import COMMAND as MESSAGE_COMMAND
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE
from qoqpit.kernel.message_envelopes import INSTRUCTIONS as MESSAGE_INSTRUCTIONS
from qoqpit.kernel.messages import Messages
from qoqpit.kernel.note_content import problems
from qoqpit.kernel.note_groups import NoteGroupStore
from qoqpit.kernel.note_notices import NoteNotices
from qoqpit.kernel.note_pdf import PDF_BROWSER, NotePdf, make_pdf
from qoqpit.kernel.note_records import (
    KEPT_VERSIONS,
    Change,
    Note,
    NoteChanged,
    NoteCreate,
    NoteInfo,
    NoteRemoved,
    NoteVersion,
    NoteWrite,
    info,
    slug,
    version_of,
)
from qoqpit.kernel.page_command_records import COMMAND as PAGE_COMMAND
from qoqpit.kernel.page_command_records import INSTRUCTIONS as PAGE_INSTRUCTIONS
from qoqpit.kernel.places import Place
from qoqpit.kernel.session_records import SessionRecord, now, refused
from qoqpit.kernel.sessions import Sessions

NOTES_CHANGED = "kernel.notes.changed"
NOTES_REMOVED = "kernel.notes.removed"
COMMAND = "qoqpit-note"
INSTRUCTIONS = (
    "You can keep notes for the person beside the chat, such as a plan, list or report "
    "with a diagram.\n"
    f'Use `"${FOLDER_VARIABLE}/{COMMAND}"` with `list`, `show`, `create` or `write`. '
    f'Run `"${FOLDER_VARIABLE}/{COMMAND}" --help` for details.\n'
    "Notes use safe HTML with inline SVG. Show a note before writing it and pass the version "
    "you read as `--base`. A write is refused if the note has changed.\n"
    "When the person asks to see a note, `open <title>` opens one you hold beside the chat on "
    "the person's page of this session, and while you talk about a part of it, "
    "`point <part>` frames that part, named by `#id`, a heading or a short quote; `clear` "
    "takes the frame away. Each says whether a page took it."
)


def edited(note: Note, by: str = "The person") -> str:
    """What the other sessions that hold the note are told when it was written `by` the
    person, a session's agent or another client."""
    return (
        f'[{by} changed the note "{note.title}" ({note.id}); it is at version '
        f'{note.version}. Show it with "${FOLDER_VARIABLE}/{COMMAND}" show {note.id} '
        "before you write it again.]"
    )


def restored(note: Note, version: int) -> str:
    """What the sessions that hold the note are told when the person has restored one of
    its earlier versions."""
    return (
        f'[The person restored version {version} of the note "{note.title}" ({note.id}); it '
        f'is at version {note.version}. Show it with "${FOLDER_VARIABLE}/{COMMAND}" show '
        f"{note.id} before you write it again.]"
    )


def started(note: Note, by: str = "The person") -> str:
    """What a session a note was started for, `by` someone else, is told."""
    return (
        f'[{by} started the note "{note.title}" ({note.id}) for this session. Show it '
        f'with "${FOLDER_VARIABLE}/{COMMAND}" show {note.id} before you write it.]'
    )


def attached(note: Note) -> str:
    """What the session the person attached a note to is told."""
    return (
        f'[The person attached the note "{note.title}" ({note.id}) to this session. Show it '
        f'with "${FOLDER_VARIABLE}/{COMMAND}" show {note.id} before you write it.]'
    )


def forked(note: Note) -> str:
    """What a fork is told of each note its original holds, which it holds too."""
    return (
        f'[This session holds the note "{note.title}" ({note.id}), as the session it was '
        f'forked from does. Show it with "${FOLDER_VARIABLE}/{COMMAND}" show {note.id} before '
        "you write it.]"
    )


def detached(note: Note) -> str:
    """What the session the person detached a note from is told."""
    return (
        f'[The person detached the note "{note.title}" ({note.id}) from this session, which '
        "no longer holds it.]"
    )


def by_whom(writer: SessionRecord | None, *, person: bool) -> str:
    """Who wrote, as the other holders are told."""
    if person:
        return "The person"
    return "Another client" if writer is None else f'Session "{writer.name}"'


def by_person(params: NoteCreate | NoteWrite) -> bool:
    """Whether the person writes; refused with a session's key."""
    if params.person and params.key is not None:
        raise refused("the person writes without a session's key")
    return params.person


def checked(content: str) -> str:
    """The content, when a note may hold it; refused with what it may not hold."""
    found = problems(content)
    if found:
        raise refused("a note may not hold " + "; ".join(found), problems="\n".join(found))
    return content


@dataclass
class Notes:
    data: Path | None
    sessions: Sessions
    messages: Messages
    publish: Callable[[str, ApiModel], object]
    writer: DataWriter
    notes: dict[str, Note] = field(default_factory=dict)
    deleted: set[str] = field(default_factory=set)
    """The ids of deleted notes, never given again."""
    unreadable: set[str] = field(default_factory=set)
    _versions: dict[str, list[NoteVersion]] = field(default_factory=dict)
    """Each note's kept versions, while nothing is kept on disk."""
    _lock: anyio.Lock = field(default_factory=anyio.Lock)
    groups: NoteGroupStore = field(init=False)
    """The groups the person puts the notes in."""
    notices: NoteNotices = field(init=False)
    """What the holders are told of changes, attaching and detaching."""

    def __post_init__(self) -> None:
        self.groups = NoteGroupStore(self.data, lambda: self.notes, self.publish, self.writer)
        self.notices = NoteNotices(self.data, self.sessions, self.writer)
        self.messages.settings.declare("kernel", NOTE_TEXT_SIZE)
        self._pdf_browser = self.messages.settings.declare("kernel", PDF_BROWSER)
        self.sessions.copies.share_notes = self.share

    async def prepare_commands(
        self, record: SessionRecord, place: Place
    ) -> tuple[dict[str, str], str | None]:
        """Install the session's commands together and describe the ones it gets."""
        environment = await self.messages.install(record, place)
        if not environment:
            return environment, None
        installed = self.messages.relays.installed(place)
        instructions = [
            text
            for name, text in (
                (COMMAND, INSTRUCTIONS),
                (MESSAGE_COMMAND, MESSAGE_INSTRUCTIONS),
                (PAGE_COMMAND, PAGE_INSTRUCTIONS),
            )
            if name in installed
        ]
        if instructions:
            instructions.append(ANSWER_LENGTH_RULES)
        return environment, "\n\n".join(instructions) or None

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Load the notes, then give the holders their owed notices until the context ends."""
        await self.load()
        async with self.notices.running():
            yield

    async def load(self) -> None:
        if self.data is not None:
            read = await anyio.to_thread.run_sync(note_records.load, self.data)
            self.notes, self.deleted, self.unreadable = read
        await self.groups.load()

    def listed(self, session: str | None) -> list[NoteInfo]:
        """Every note, or those the session holds, the oldest first."""
        if session is not None:
            self.sessions.record(session)
        found = [n for n in self.notes.values() if session is None or session in n.holders]
        return [info(note) for note in sorted(found, key=lambda note: (note.created, note.id))]

    def note(self, id: str) -> Note:
        note = self.notes.get(id)
        if note is None:
            raise RpcError(INVALID_PARAMS, "Unknown note", {"id": id})
        return note

    async def read(self, id: str, version: int | None) -> Note:
        """The note, or an earlier version of it while that is kept."""
        note = self.note(id)
        if version is None or version == note.version:
            return note
        kept = await self._kept(note, version)
        return note.model_copy(
            update={
                "version": kept.version,
                "title": kept.title,
                "writer": kept.writer,
                "person": kept.person,
                "updated": kept.written,
                "written": kept.written,
                "content": kept.content,
            }
        )

    async def _kept(self, note: Note, version: int) -> NoteVersion:
        """A kept version of the note; refused when it is not kept."""
        found = (each for each in await self.versions(note.id) if each.version == version)
        if (kept := next(found, None)) is None:
            reason = f"version {version} of the note is not kept"
            raise refused(f"{reason}; it is at version {note.version}", id=note.id)
        return kept

    async def pdf(self, id: str, version: int | None) -> NotePdf:
        """The note, or a kept earlier version of it, as a PDF made on this computer."""
        note = await self.read(id, version)
        chosen = self.messages.settings.value(self._pdf_browser)
        return await make_pdf(note, chosen, None if self.data is None else self.data / "pdf")

    async def versions(self, id: str) -> list[NoteVersion]:
        note = self.note(id)
        if self.data is None:
            return list(self._versions.get(id, []))
        return await anyio.to_thread.run_sync(note_records.versions, self.data, note)

    async def _writer(self, key: str | None) -> SessionRecord | None:
        """The session the key names; for its side chat, the session it is beside, whose
        notes it writes on its behalf."""
        writer = None if key is None else await self.messages.sender(key)
        if writer is None or writer.side is None:
            return writer
        return self.sessions.record(writer.side.session)

    def _holder(self, id: str) -> str:
        self.sessions.record(id)
        return id

    async def create(self, params: NoteCreate) -> Note:
        """Create the note at version 1, held by the session the key names and `session`;
        the agent of `session` is told of a note the person starts."""
        title, content, session, id = params.title, params.content, params.session, params.id
        person = by_person(params)
        writer = await self._writer(params.key)
        author = None if writer is None else writer.id
        named = [] if author is None else [author]
        holders = list(dict.fromkeys([*named, *([self._holder(session)] if session else [])]))
        async with self._lock:
            if id is not None and id in self.deleted:
                raise refused(
                    f"the id {id} was a deleted note's; choose another", id=id, taken="deleted"
                )
            if id is not None and id in self.unreadable:
                raise refused("the id names an unreadable note", id=id, taken="unreadable")
            if id is not None and id in self.notes:
                known = self.notes[id]
                same = (known.title, known.content, known.writer, known.person, known.version)
                if same != (title, content, author, person, 1):
                    raise refused(f"there is a note {id} already", id=id, taken="note")
                return known
            created = now()
            note = Note(
                id=id or self._new_id(title),
                title=title,
                content=checked(content),
                holders=holders,
                writer=author,
                person=person,
                version=1,
                created=created,
                updated=created,
                written=created,
            )
            await self._keep(note, version=True)
        self._changed(note, "created")
        if session is not None and session != author:
            told = started(note, by_whom(writer, person=person))
            await self.notices.tell(note, told, [session], "started")
        return note

    def _new_id(self, title: str) -> str:
        base, taken = slug(title), self.notes.keys() | self.deleted | self.unreadable
        ids = (f"{base}-{number}" for number in range(2, len(taken) + 3))
        return base if base not in taken else next(id for id in ids if id not in taken)

    async def write(self, params: NoteWrite) -> Note:
        """Write a new version of the note, based on version `base`; refused, and the note
        left as it is, when it has moved on since. The write is told to every other session
        that holds the note."""
        id, content, base, title = params.id, params.content, params.base, params.title
        self.note(id)
        checked(content)
        person = by_person(params)
        writer = await self._writer(params.key)
        async with self._lock:
            note = self.note(id)
            if writer is not None:
                self._may_write(note, writer)
            if base != note.version:
                raise self._stale(note, base)
            holders = note.holders
            if writer is not None and writer.id not in holders:
                holders = [*holders, writer.id]
            at = now()
            written = note.model_copy(
                update={
                    "content": content,
                    "title": title or note.title,
                    "writer": None if writer is None else writer.id,
                    "person": person,
                    "version": note.version + 1,
                    "updated": at,
                    "written": at,
                    "holders": holders,
                }
            )
            await self._keep(written, version=True)
        self._changed(written, "written")
        if writer is not None:
            await self.notices.forget(writer.id, id)
        others = [holder for holder in written.holders if writer is None or holder != writer.id]
        await self.notices.tell(written, edited(written, by_whom(writer, person=person)), others)
        return written

    async def restore(self, id: str, version: int, base: int) -> Note:
        """Make an earlier version's content the note's newest version, written by the
        person, seen from version `base`; refused, and the note left as it is, when the note
        has moved on since or the version is not kept. It removes no version, though like
        every write it may push the oldest out of the last `KEPT_VERSIONS` kept; every
        session that holds the note is told once."""
        async with self._lock:
            note = self.note(id)
            if base != note.version:
                raise self._stale(note, base)
            if version == note.version:
                raise refused(f"version {version} is the note's current version", id=id)
            kept = await self._kept(note, version)
            at = now()
            update = {"content": kept.content, "writer": None, "person": True}
            written = note.model_copy(
                update=update | {"version": note.version + 1, "updated": at, "written": at}
            )
            await self._keep(written, version=True)
        self._changed(written, "written")
        await self.notices.tell(written, restored(written, version), written.holders)
        return written

    def _may_write(self, note: Note, writer: SessionRecord) -> None:
        """A session writes the notes it holds, and a note none of whose holders is kept."""
        kept = [self.sessions.records.get(holder) for holder in note.holders]
        names = [record.name for record in kept if record is not None and record.ended is None]
        if writer.id not in note.holders and names:
            held = ", ".join(f'"{name}"' for name in names)
            raise refused(
                f"the note {note.id} is held by {held}, not by this session; ask the person "
                "to attach it to this session, or create a note of its own",
                id=note.id,
            )

    def _stale(self, note: Note, base: int) -> RpcError:
        record = None if note.writer is None else self.sessions.records.get(note.writer)
        who = (
            "the person"
            if note.person
            else "another client"
            if note.writer is None
            else f'session "{record.name}"'
            if record
            else note.writer
        )
        when = (
            f" at {note.written.isoformat(timespec='seconds')}" if note.written is not None else ""
        )
        return refused(
            f"the note {note.id} was written again after version {base}: it is at version "
            f"{note.version}, written by {who}{when}. Show it again and make the change "
            "in what it says now",
            id=note.id,
            version=str(note.version),
        )

    async def rename(self, id: str, title: str) -> Note:
        return await self._change(id, "renamed", lambda _note: {"title": title})

    async def attach(self, id: str, session: str, told: Callable[[Note], str] = attached) -> Note:
        """Let the session hold the note too; its agent is told once it holds it anew."""
        self._holder(session)
        anew: list[bool] = []

        def joined(note: Note) -> dict[str, object]:
            anew.append(session not in note.holders)
            return {"holders": list(dict.fromkeys([*note.holders, session]))}

        note = await self._change(id, "attached", joined, session)
        if anew[-1]:
            await self.notices.tell(note, told(note), [session], "attached")
        return note

    async def share(self, original: str, fork: str) -> None:
        """Let the fork hold every note its original holds, its agent told of each once."""
        for id in [note.id for note in self.notes.values() if original in note.holders]:
            await self.attach(id, fork, forked)

    async def detach(self, id: str, session: str) -> Note:
        def without(note: Note) -> dict[str, object]:
            if session not in note.holders:
                raise refused(f"the session {session} does not hold the note", id=id)
            return {"holders": [holder for holder in note.holders if holder != session]}

        note = await self._change(id, "detached", without, session)
        await self.notices.tell(note, detached(note), [session], "detached")
        return note

    async def _change(
        self,
        id: str,
        change: Change,
        update: Callable[[Note], dict[str, object]],
        session: str | None = None,
    ) -> Note:
        """Change what the note is without writing a new version of its content."""
        async with self._lock:
            note = self.note(id)
            changed = note.model_copy(update=update(note))
            if changed == note:
                return note
            changed = changed.model_copy(update={"updated": now()})
            await self._keep(changed, version=False)
        self._changed(changed, change, session)
        return changed

    async def delete(self, id: str) -> None:
        async with self._lock:
            self.note(id)
            deleted = self.deleted | {id}

            def accept(_: None) -> None:
                self.deleted = deleted
                del self.notes[id]
                self._versions.pop(id, None)

            if self.data is None:
                accept(None)
            else:
                remove = partial(note_records.remove, self.data, id, deleted)
                await self.writer.commit(remove, accept=accept)
        self.publish(NOTES_REMOVED, NoteRemoved(id=id))
        await self.notices.forget_note(id)

    async def _keep(self, note: Note, *, version: bool) -> None:
        """Keep the note, with its current version when it is a new one; it counts only
        once kept."""

        def accept(_: None) -> None:
            self.notes[note.id] = note

        if self.data is None:
            if version:
                kept = [*self._versions.get(note.id, []), version_of(note)]
                self._versions[note.id] = kept[-KEPT_VERSIONS:]
            accept(None)
        else:
            save = partial(note_records.save, self.data, note, version=version)
            await self.writer.commit(save, accept=accept)

    def _changed(self, note: Note, change: Change, session: str | None = None) -> None:
        self.publish(NOTES_CHANGED, NoteChanged(note=info(note), change=change, session=session))

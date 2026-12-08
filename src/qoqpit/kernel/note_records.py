"""Notes as the API shows them, and what the kernel keeps of them in the data directory:
each note in a file of its own, `notes/<id>.json`, and each of its versions, the current
one too, in `note-versions/<id>/<version>.json`, the newest `KEPT_VERSIONS` of them."""

import logging
import re
import unicodedata
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import KeptFiles, keep_unreadable, read_json, read_object, stored_fields

log = logging.getLogger(__name__)

NOTES = "notes"
VERSIONS = "note-versions"
DELETED = "deleted-notes.json"
"""The ids of deleted notes, which no note gets again, so that a write based on a version of
a deleted note never lands in another."""
KEPT_VERSIONS = 20
"""Versions of a note kept, the current one among them; unreadable files are preserved."""
ID = r"^[a-z0-9][a-z0-9-]{0,59}$"
NoteId = Annotated[str, StringConstraints(pattern=ID)]
"""A note's id: lowercase letters, digits and dashes, at most 60."""
Title = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[^\n]*\S[^\n]*$")]
"""A note's title: one line of at most 200 characters, not only spaces."""
Content = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
"""A note's content, not only spaces; `note_content` says what it may hold."""
UNDIVIDED = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D", "ß": "ss"})
"""Letters that are not a plain letter with a mark, as an id spells them."""
Change = Literal["created", "written", "renamed", "attached", "detached"]


class NoteInfo(ApiModel):
    """A note without its content."""

    id: str
    title: str
    holders: list[str]
    """The sessions that hold it, in the order they came to: the one that created it, and
    those it was attached to."""
    writer: str | None
    """The session whose agent wrote this version, or None for the person or another
    client."""
    person: bool = False
    """Whether the person wrote this version, from the page or another client of theirs."""
    version: int
    """1 when created, one more with every write; a write names the version it is based on."""
    created: datetime
    updated: datetime
    """When the note last changed, including its title and holders."""
    written: datetime | None = None
    """When this content version was written, if its time is known."""


class Note(NoteInfo):
    content: str
    """HTML of the safe subset that `note_content` states, with inline SVG."""


class NoteVersion(ApiModel):
    """One version of a note, as it was written."""

    version: int
    title: str
    writer: str | None
    written: datetime
    content: str
    person: bool = False


class NoteVersionInfo(ApiModel):
    version: int
    title: str
    writer: str | None
    written: datetime
    person: bool = False


class NoteQuery(ApiModel):
    session: str | None = None
    """Only the notes this session holds; without it, every note."""


class NoteList(ApiModel):
    notes: list[NoteInfo]
    """The oldest first."""


class NoteRead(ApiModel):
    id: str
    version: int | None = Field(default=None, ge=1)
    """An earlier version, while it is kept; without it, the current one."""


class NoteRef(ApiModel):
    id: str


class NoteCreate(ApiModel):
    title: Title
    content: Content
    key: str | None = None
    """The creating session's message key: the note is then held by that session and
    written by its agent. Without it, the note is written by another client."""
    session: str | None = None
    """A session to hold the note, besides the one the key names."""
    id: NoteId | None = None
    """The note's id; without it, one made from the title. Creating again with the same
    id, title and content creates nothing new."""
    person: bool = False
    """Made by the person, not with a key: the agent of `session` is told it exists."""


class NoteWrite(ApiModel):
    id: str
    content: Content
    base: int = Field(ge=1)
    """The version the content is based on: the one the writer read. The write is refused
    when the note has moved on since."""
    title: Title | None = None
    key: str | None = None
    """The writing session's message key; without it, another client writes."""
    person: bool = False
    """Written by the person, not with a key: every session that holds the note and runs
    is told, once, to read it again before it writes."""


class NoteRestore(ApiModel):
    id: str
    version: int = Field(ge=1)
    """The kept earlier version whose content becomes the newest."""
    base: int = Field(ge=1)
    """The version the person saw as the current one; the restore is refused when the note
    has moved on since."""


class NoteRename(ApiModel):
    id: str
    title: Title


class NoteHolding(ApiModel):
    id: str
    session: str


class NoteChanged(ApiModel):
    note: NoteInfo
    change: Change
    session: str | None = None
    """The session attached or detached."""


class NoteRemoved(ApiModel):
    id: str


class NoteVersions(ApiModel):
    versions: list[NoteVersionInfo]
    """The kept versions, the oldest first; the last is the current one."""


def info(note: Note) -> NoteInfo:
    return NoteInfo.model_validate(note.model_dump(exclude={"content"}))


def version_of(note: Note) -> NoteVersion:
    """Snapshot a note just after a content write, while the two times agree."""
    return NoteVersion(
        version=note.version,
        title=note.title,
        writer=note.writer,
        written=note.updated,
        content=note.content,
        person=note.person,
    )


def slug(title: str) -> str:
    """An id made from a title: its letters without accents and its digits, lowercase,
    joined by dashes."""
    plain = unicodedata.normalize("NFKD", title.translate(UNDIVIDED)).encode("ascii", "ignore")
    words = re.findall(r"[a-z0-9]+", plain.decode().lower())
    return "-".join(words)[:50].strip("-") or "note"


def load(data: Path) -> tuple[dict[str, Note], set[str], set[str]]:
    """The readable notes, deleted ids, and ids reserved by unreadable files."""
    ids = read_json(data / DELETED).get("ids", [])
    deleted = {id for id in ids if isinstance(id, str)} if isinstance(ids, list) else set()
    notes = {}
    folder = data / NOTES
    unreadable = {
        path.name.removesuffix(".json.unreadable") for path in folder.glob("*.json.unreadable")
    }
    for path in sorted(folder.glob("*.json")):
        note = None
        with suppress(TypeError, ValueError, OSError):
            note = Note.model_validate(read_object(path), extra="allow")
        if note is None or note.id != path.stem:
            unreadable.add(path.stem)
            log.warning("note %s is unreadable", path.name)
            continue
        if note.id not in deleted:
            notes[note.id] = note.model_copy(update={"written": _written(data, note)})
    return notes, deleted, unreadable


def save(data: Path, note: Note, files: KeptFiles, *, version: bool) -> None:
    """Keep the note, and with `version` its current version. The version is kept first, so
    that a note kept always has its own, and the oldest beyond `KEPT_VERSIONS` are forgotten
    only once the note is kept, so that a write that fails leaves every kept version."""
    folder = data / VERSIONS / note.id
    if version:
        path = folder / f"{note.version}.json"
        if path.exists(follow_symlinks=False):
            _preserve_unreadable_version(path, note.version)
        files.json(path, version_of(note).model_dump(mode="json"))
    fields = stored_fields(note)
    fields.pop("written")
    files.json(data / NOTES / f"{note.id}.json", fields)
    if version:
        try:
            _forget_old_versions(folder, note.version - KEPT_VERSIONS, files)
        except OSError as error:
            log.warning("old versions of note %s are kept for now: %s", note.id, error)


def _read_version(path: Path, number: int) -> NoteVersion:
    kept = NoteVersion.model_validate(read_object(path), extra="allow")
    if kept.version != number:
        raise ValueError(f"{path.name} contains version {kept.version}, expected {number}")
    return kept


def _written(data: Path, note: Note) -> datetime | None:
    """Read the content timestamp from its saved version."""
    if note.version == 1:
        return note.created
    with suppress(TypeError, ValueError, OSError):
        return _read_version(
            data / VERSIONS / note.id / f"{note.version}.json", note.version
        ).written
    return None


def _preserve_unreadable_version(path: Path, number: int) -> None:
    try:
        _read_version(path, number)
    except (TypeError, ValueError, OSError):
        keep_unreadable(path, move=False)


def _forget_old_versions(folder: Path, cutoff: int, files: KeptFiles) -> None:
    for path in folder.glob("*.json"):
        if path.stem.isdecimal() and (number := int(path.stem)) <= cutoff:
            try:
                _preserve_unreadable_version(path, number)
                files.remove(path)
            except OSError as error:
                log.warning("old version %s is kept for now: %s", path, error)


def versions(data: Path, note: Note) -> list[NoteVersion]:
    """The note's kept versions, the oldest first; one that cannot be read is left out."""
    found = []
    for path in (data / VERSIONS / note.id).glob("*.json"):
        if path.stem.isdecimal() and (
            note.version - KEPT_VERSIONS < (number := int(path.stem)) <= note.version
        ):
            try:
                found.append(_read_version(path, number))
            except (TypeError, ValueError, OSError):
                log.warning("version %s of note %s is unreadable", path.stem, note.id)
    return sorted(found, key=lambda kept: kept.version)


def remove(data: Path, id: str, deleted: set[str], files: KeptFiles) -> None:
    """Delete the note, its id kept among `deleted` first, so that it is never given again."""
    path = data / DELETED
    content = read_json(path)
    ids = content.get("ids", [])
    if not isinstance(ids, list):
        keep_unreadable(path, move=False)
        ids = []
    remaining = [entry for entry in ids if not isinstance(entry, str)]
    files.json(path, {**content, "ids": [*sorted(deleted), *remaining]})
    try:
        files.remove(data / NOTES / f"{id}.json")
    except OSError as error:
        log.warning("the deleted note %s could not be cleaned up: %s", id, error)
    with suppress(OSError):
        files.remove_tree(data / VERSIONS / id)

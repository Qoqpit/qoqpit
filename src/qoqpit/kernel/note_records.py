"""Notes as the API shows them, and what the kernel keeps of them in the data directory:
each note in a file of its own, `notes/<id>.json`, and each of its versions, the current
one too, in `note-versions/<id>/<version>.json`, the newest `KEPT_VERSIONS` of them."""

import logging
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import read_json, write_json

log = logging.getLogger(__name__)

NOTES = "notes"
VERSIONS = "note-versions"
DELETED = "deleted-notes.json"
"""The ids of deleted notes, which no note gets again, so that a write based on a version of
a deleted note never lands in another."""
KEPT_VERSIONS = 20
"""Versions of a note kept, the current one among them; older ones are forgotten."""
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
    """The session whose agent wrote this version, or None for another client."""
    version: int
    """1 when created, one more with every write; a write names the version it is based on."""
    created: datetime
    updated: datetime
    """When this version was written, or the note last renamed or attached."""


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


class NoteVersionInfo(ApiModel):
    version: int
    title: str
    writer: str | None
    written: datetime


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


class NoteWrite(ApiModel):
    id: str
    content: Content
    base: int = Field(ge=1)
    """The version the content is based on: the one the writer read. The write is refused
    when the note has moved on since."""
    title: Title | None = None
    key: str | None = None
    """The writing session's message key; without it, another client writes."""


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
    return NoteVersion(
        version=note.version,
        title=note.title,
        writer=note.writer,
        written=note.updated,
        content=note.content,
    )


def slug(title: str) -> str:
    """An id made from a title: its letters without accents and its digits, lowercase,
    joined by dashes."""
    plain = unicodedata.normalize("NFKD", title.translate(UNDIVIDED)).encode("ascii", "ignore")
    words = re.findall(r"[a-z0-9]+", plain.decode().lower())
    return "-".join(words)[:50].strip("-") or "note"


def load(data: Path) -> tuple[dict[str, Note], set[str]]:
    """The notes kept in `data` and the ids of those deleted; a note that cannot be read is
    left out and logged by name, and so is one deleted whose file a failure left."""
    deleted = set(read_json(data / DELETED).get("ids", []))
    notes = {}
    for path in sorted((data / NOTES).glob("*.json")):
        try:
            note = Note.model_validate(read_json(path))
        except ValidationError as error:
            log.warning("note %s is unreadable: %d problems", path.name, error.error_count())
            continue
        if note.id not in deleted:
            notes[note.id] = note
    return notes, deleted


def save(data: Path, note: Note, *, version: bool) -> None:
    """Keep the note, and with `version` its current version. The version is kept first, so
    that a note kept always has its own, and the oldest beyond `KEPT_VERSIONS` are forgotten
    only once the note is kept, so that a write that fails leaves every kept version."""
    folder = data / VERSIONS / note.id
    if version:
        write_json(folder / f"{note.version}.json", version_of(note).model_dump(mode="json"))
    write_json(data / NOTES / f"{note.id}.json", note.model_dump(mode="json"))
    if version:
        try:
            for old in folder.glob("*.json"):
                if old.stem.isdigit() and int(old.stem) <= note.version - KEPT_VERSIONS:
                    old.unlink(missing_ok=True)
        except OSError as error:
            log.warning("old versions of note %s are kept for now: %s", note.id, error)


def versions(data: Path, note: Note) -> list[NoteVersion]:
    """The note's kept versions, the oldest first; one that cannot be read is left out."""
    found = []
    for path in (data / VERSIONS / note.id).glob("*.json"):
        if path.stem.isdigit() and note.version - KEPT_VERSIONS < int(path.stem) <= note.version:
            try:
                found.append(NoteVersion.model_validate(read_json(path)))
            except ValidationError:
                log.warning("version %s of note %s is unreadable", path.stem, note.id)
    return sorted(found, key=lambda kept: kept.version)


def remove(data: Path, id: str, deleted: set[str]) -> None:
    """Delete the note, its id kept among `deleted` first, so that it is never given again."""
    write_json(data / DELETED, {"ids": sorted(deleted)})
    try:
        (data / NOTES / f"{id}.json").unlink(missing_ok=True)
    except OSError as error:
        log.warning("the deleted note %s could not be cleaned up: %s", id, error)
    shutil.rmtree(data / VERSIONS / id, ignore_errors=True)

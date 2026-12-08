"""Groups of notes, which the person makes, names, folds and orders on the page, kept by the
kernel in `note-groups.json` so that every open page shows the same.

A note is in at most one group. The groups are in the order the person put them; the notes
of a group, and the notes in none after the groups, come newest change first, so that a
note is never placed by hand. A group goes only when it is dissolved, never because it is
empty, and its notes stay. A deleted note leaves its group by itself: an id that names no
note is left out of every answer and of the next write.
"""

import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Annotated, Any

import anyio
import anyio.to_thread
from pydantic import Field, StringConstraints, ValidationError

from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.data import DataWriter, KeptFiles, read_json
from qoqpit.kernel.note_records import Note

GROUPS = "note-groups.json"
NOTE_GROUPS_CHANGED = "kernel.noteGroups.changed"
GroupName = Annotated[
    str, StringConstraints(min_length=1, max_length=80, pattern=r"^[^\n]*\S[^\n]*$")
]
"""A group's name: one line of at most 80 characters, not only spaces."""


class NoteGroup(ApiModel):
    id: str
    name: str
    open: bool = True
    """False while the group is folded."""
    notes: list[str] = Field(default_factory=list)
    """The ids of its notes, newest change first."""


class NoteGroups(ApiModel):
    groups: list[NoteGroup]
    """In the order the person put them."""
    loose: list[str]
    """The ids of the notes in no group, newest change first."""


class GroupCreate(ApiModel):
    name: GroupName
    notes: list[str] = Field(default_factory=list)
    """Notes to put in it, taken from the groups they were in."""
    before: str | None = None
    """The group it goes before; without it, after the last."""


class GroupChange(ApiModel):
    id: str
    name: GroupName | None = None
    open: bool | None = None


class GroupMove(ApiModel):
    id: str
    before: str | None = None
    """The group it goes before; without it, after the last."""


class GroupRef(ApiModel):
    id: str


class NotePlace(ApiModel):
    note: str
    group: str | None = None
    """The group the note goes into; without it, the note leaves its group."""


def load(data: Path) -> list[NoteGroup]:
    """The readable groups kept; one that cannot be read is left out."""
    found = read_json(data / GROUPS).get("groups", [])
    groups = []
    for entry in found if isinstance(found, list) else []:
        try:
            groups.append(NoteGroup.model_validate(entry))
        except ValidationError:
            continue
    return groups


def save(data: Path, groups: list[NoteGroup], files: KeptFiles) -> None:
    files.json(data / GROUPS, {"groups": [group.model_dump(mode="json") for group in groups]})


def newest_first(notes: Mapping[str, Note], ids: list[str]) -> list[str]:
    kept = [id for id in ids if id in notes]
    return sorted(kept, key=lambda id: (notes[id].updated, id), reverse=True)


@dataclass
class NoteGroupStore:
    data: Path | None
    notes: Callable[[], Mapping[str, Note]]
    publish: Callable[[str, ApiModel], object]
    writer: DataWriter
    groups: list[NoteGroup] = field(default_factory=list)
    _lock: anyio.Lock = field(default_factory=anyio.Lock)

    async def load(self) -> None:
        if self.data is not None:
            self.groups = await anyio.to_thread.run_sync(load, self.data)

    def arranged(self) -> NoteGroups:
        notes, placed = self.notes(), set[str]()
        groups = []
        for group in self.groups:
            members = [id for id in group.notes if id not in placed]
            placed.update(members)
            groups.append(group.model_copy(update={"notes": newest_first(notes, members)}))
        loose = newest_first(notes, [id for id in notes if id not in placed])
        return NoteGroups(groups=groups, loose=loose)

    def _group(self, id: str) -> NoteGroup:
        found = next((group for group in self.groups if group.id == id), None)
        if found is None:
            raise RpcError(INVALID_PARAMS, "Unknown group", {"id": id})
        return found

    def _note(self, id: str) -> str:
        if id not in self.notes():
            raise RpcError(INVALID_PARAMS, "Unknown note", {"id": id})
        return id

    async def create(self, name: str, notes: list[str], before: str | None) -> NoteGroup:
        members = list(dict.fromkeys(self._note(id) for id in notes))
        group = NoteGroup(id=secrets.token_hex(4), name=name, notes=members)
        async with self._lock:
            groups = [_without(each, members) for each in self.groups]
            await self._keep(_placed(groups, group, before, self._group))
        return next(each for each in self.arranged().groups if each.id == group.id)

    async def change(self, id: str, *, name: str | None, opened: bool | None) -> NoteGroup:
        update: dict[str, Any] = {"name": name, "open": opened}
        update = {key: value for key, value in update.items() if value is not None}
        async with self._lock:
            self._group(id)
            changed = [g.model_copy(update=update) if g.id == id else g for g in self.groups]
            await self._keep(changed)
        return next(each for each in self.arranged().groups if each.id == id)

    async def move(self, id: str, before: str | None) -> None:
        async with self._lock:
            group = self._group(id)
            if before == id:
                return
            rest = [each for each in self.groups if each.id != id]
            await self._keep(_placed(rest, group, before, self._group))

    async def dissolve(self, id: str) -> None:
        async with self._lock:
            self._group(id)
            await self._keep([group for group in self.groups if group.id != id])

    async def place(self, note: str, group: str | None) -> None:
        self._note(note)
        async with self._lock:
            if group is not None:
                self._group(group)
            groups = [
                each.model_copy(update={"notes": [*each.notes, note]})
                if each.id == group
                else _without(each, [note])
                for each in self.groups
            ]
            await self._keep(groups)

    async def _keep(self, groups: list[NoteGroup]) -> None:
        """Keep the groups, without the ids of notes that are gone; they count only once
        kept, and every page then learns of them."""
        notes = self.notes()
        groups = [
            group.model_copy(update={"notes": [id for id in group.notes if id in notes]})
            for group in groups
        ]

        def accept(_: None) -> None:
            self.groups = groups

        if self.data is None:
            accept(None)
        else:
            await self.writer.commit(partial(save, self.data, groups), accept=accept)
        self.publish(NOTE_GROUPS_CHANGED, self.arranged())


def _without(group: NoteGroup, notes: list[str]) -> NoteGroup:
    return group.model_copy(update={"notes": [id for id in group.notes if id not in notes]})


def _placed(
    groups: list[NoteGroup],
    group: NoteGroup,
    before: str | None,
    known: Callable[[str], NoteGroup],
) -> list[NoteGroup]:
    """`groups` with `group` before the group `before`, else after the last."""
    if before is None:
        return [*groups, group]
    known(before)
    at = next((index for index, each in enumerate(groups) if each.id == before), len(groups))
    return [*groups[:at], group, *groups[at:]]

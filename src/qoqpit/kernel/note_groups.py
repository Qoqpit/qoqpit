"""Groups of notes, which the person makes, names, folds and orders on the page, kept by the
kernel in `note-groups.json` so that every open page shows the same.

A note is in at most one group. The groups are in the order the person put them; the notes
of a group, and the notes in none after the groups, come newest change first, so that a
note is never placed by hand. A group goes only when it is dissolved, never because it is
empty, and its notes stay. A deleted note leaves its group by itself: an id that names no
note is left out of every answer and of the next write. item_groups.py keeps them.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import DataWriter
from qoqpit.kernel.item_groups import Grouping, GroupName, ItemGroups
from qoqpit.kernel.note_records import Note

GROUPS = "note-groups.json"
NOTE_GROUPS_CHANGED = "kernel.noteGroups.changed"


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


class NotePlace(ApiModel):
    note: str
    group: str | None = None
    """The group the note goes into; without it, the note leaves its group."""


def newest_first(notes: Mapping[str, Note], ids: list[str]) -> list[str]:
    kept = [id for id in ids if id in notes]
    return sorted(kept, key=lambda id: (notes[id].updated, id), reverse=True)


@dataclass
class NoteGroupStore:
    data: Path | None
    notes: Callable[[], Mapping[str, Note]]
    publish: Callable[[str, ApiModel], object]
    writer: DataWriter
    items: ItemGroups = field(init=False)

    def __post_init__(self) -> None:
        self.items = ItemGroups(
            self.data,
            GROUPS,
            "notes",
            "note",
            known=lambda: list(self.notes()),
            changed=lambda: self.publish(NOTE_GROUPS_CHANGED, self.arranged()),
            writer=self.writer,
        )

    async def load(self) -> None:
        await self.items.load()

    def shown(self, group: Grouping) -> NoteGroup:
        notes = newest_first(self.notes(), group.members)
        return NoteGroup(id=group.id, name=group.name, open=group.open, notes=notes)

    def arranged(self) -> NoteGroups:
        notes = self.notes()
        groups = [self.shown(unit) for unit in self.items.arranged() if isinstance(unit, Grouping)]
        placed = {id for group in groups for id in group.notes}
        loose = newest_first(notes, [id for id in notes if id not in placed])
        return NoteGroups(groups=groups, loose=loose)

    async def create(self, name: str, notes: list[str], before: str | None) -> NoteGroup:
        return self.shown(await self.items.create(name, notes, before))

    async def change(self, id: str, *, name: str | None, opened: bool | None) -> NoteGroup:
        return self.shown(await self.items.change(id, name=name, opened=opened))

    async def move(self, id: str, before: str | None) -> None:
        await self.items.move(id, before)

    async def dissolve(self, id: str) -> None:
        await self.items.dissolve(id)

    async def place(self, note: str, group: str | None) -> None:
        await self.items.place(note, group)

"""Named groups the person puts items in, in the person's order, kept by the kernel in a file
of its data folder so that every open page shows the same: the groups of notes
(note_groups.py) and of sessions (session_groups.py).

An item is in at most one group. A group goes only when it is dissolved, never because it
is empty. An id that names no item any more, a deleted note or a removed session, is left
out of every answer and of the next write. Where the items' own order counts (`ordered`),
the items in no group keep the person's place among the groups and a new item comes after
the rest; otherwise only the groups are kept, and the caller orders the items. A change
that leaves everything where it was is neither written nor told.
"""

import secrets
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Annotated, Any

import anyio
import anyio.to_thread
from pydantic import Field, StringConstraints, ValidationError

from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.data import DataWriter, KeptFiles, read_json

GROUP = "group:"
"""Marks a group's id in the kept order, which holds the ids of the items in no group too."""
GroupName = Annotated[
    str, StringConstraints(min_length=1, max_length=80, pattern=r"^[^\n]*\S[^\n]*$")
]
"""A group's name: one line of at most 80 characters, not only spaces."""


class Grouping(ApiModel):
    """A group as kept: its items in the person's order."""

    id: str
    name: str
    open: bool = True
    members: list[str] = Field(default_factory=list)


class GroupChange(ApiModel):
    id: str
    name: GroupName | None = None
    open: bool | None = None
    """False to fold the group, true to unfold it."""


class GroupMove(ApiModel):
    id: str
    before: str | None = None
    """The group, or the item in no group, it goes before; without it, after the last."""


class GroupRef(ApiModel):
    id: str


Unit = Grouping | str
"""A group, or an item in no group."""


def key(unit: Unit) -> str:
    return unit.id if isinstance(unit, Grouping) else unit


def without(units: list[Unit], items: Collection[str], keep: Unit | None = None) -> list[Unit]:
    """`units` with `items` taken out of the list and out of every group but `keep`."""
    return [
        unit
        if unit is keep or not isinstance(unit, Grouping)
        else unit.model_copy(update={"members": [id for id in unit.members if id not in items]})
        for unit in units
        if isinstance(unit, Grouping) or unit not in items
    ]


def position(keys: Sequence[str], before: str | None) -> int:
    """Where something goes before `before`, or after the last."""
    if before is None:
        return len(keys)
    if before not in keys:
        raise RpcError(INVALID_PARAMS, "Unknown place", {"before": before})
    return keys.index(before)


@dataclass
class ItemGroups:
    data: Path | None
    file: str
    members: str
    """The field a group's items are kept under in the file."""
    item: str
    """What an item is called in an error."""
    known: Callable[[], Sequence[str]]
    """The items there are, in their own order."""
    changed: Callable[[], object]
    """Told once a change is kept."""
    writer: DataWriter
    ordered: bool = False
    units: list[Unit] = field(default_factory=list)
    _loaded: bool = False
    _lock: anyio.Lock = field(default_factory=anyio.Lock)

    async def load(self) -> None:
        if self.data is not None:
            self.units = await anyio.to_thread.run_sync(self._read, self.data)
        self._loaded = True

    async def ready(self) -> None:
        if not self._loaded:
            async with self._lock:
                if not self._loaded:
                    await self.load()

    def _read(self, data: Path) -> list[Unit]:
        """The readable groups and order kept; a group that cannot be read is left out."""
        found = read_json(data / self.file)
        groups: dict[str, Grouping] = {}
        entries = found.get("groups")
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            fields = {name: value for name, value in entry.items() if name != self.members}
            try:
                group = Grouping.model_validate({**fields, "members": entry.get(self.members, [])})
            except ValidationError:
                continue
            groups.setdefault(group.id, group)
        order = found.get("order")
        units: list[Unit] = []
        for each in order if self.ordered and isinstance(order, list) else []:
            if not isinstance(each, str):
                continue
            if each.startswith(GROUP):
                if (id := each.removeprefix(GROUP)) in groups:
                    units.append(groups.pop(id))
            elif each not in units:
                units.append(each)
        return [*units, *groups.values()]

    def _write(self, data: Path, units: list[Unit], files: KeptFiles) -> None:
        groups = [
            {"id": unit.id, "name": unit.name, "open": unit.open, self.members: unit.members}
            for unit in units
            if isinstance(unit, Grouping)
        ]
        content: dict[str, Any] = {"groups": groups}
        if self.ordered:
            content["order"] = [
                GROUP + unit.id if isinstance(unit, Grouping) else unit for unit in units
            ]
        files.json(data / self.file, content)

    def arranged(self) -> list[Unit]:
        """The groups with the items there are, each once; where the order counts, the items
        in no group among them and the new ones after the rest."""
        known = self.known()
        there, placed = set(known), set[str]()
        units: list[Unit] = []
        for unit in self.units:
            if isinstance(unit, Grouping):
                members = [id for id in dict.fromkeys(unit.members) if id in there - placed]
                placed.update(members)
                units.append(unit.model_copy(update={"members": members}))
            elif self.ordered and unit in there - placed:
                placed.add(unit)
                units.append(unit)
        return [*units, *(id for id in known if id not in placed)] if self.ordered else units

    def group(self, id: str) -> Grouping:
        found = next((u for u in self.arranged() if isinstance(u, Grouping) and u.id == id), None)
        if found is None:
            raise RpcError(INVALID_PARAMS, "Unknown group", {"id": id})
        return found

    def require(self, item: str) -> str:
        if item not in self.known():
            raise RpcError(INVALID_PARAMS, f"Unknown {self.item}", {"id": item})
        return item

    async def create(self, name: str, items: list[str], before: str | None) -> Grouping:
        """A new group before the group or item `before`, else after the last, with `items`
        taken from where they were."""
        await self.ready()
        members = list(dict.fromkeys(self.require(item) for item in items))
        group = Grouping(id=secrets.token_hex(4), name=name, members=members)
        async with self._lock:
            units = self.arranged()
            at = position([key(unit) for unit in units], before)
            await self._keep(without([*units[:at], group, *units[at:]], members, group))
        return self.group(group.id)

    async def change(self, id: str, *, name: str | None, opened: bool | None) -> Grouping:
        await self.ready()
        update: dict[str, Any] = {"name": name, "open": opened}
        update = {part: value for part, value in update.items() if value is not None}
        async with self._lock:
            group = self.group(id)
            changed = group.model_copy(update=update)
            await self._keep([changed if unit == group else unit for unit in self.arranged()])
        return self.group(id)

    async def move(self, id: str, before: str | None) -> None:
        """Move a group before the group or item `before`, else after the last."""
        await self.ready()
        async with self._lock:
            group = self.group(id)
            if before == id:
                return
            rest = [unit for unit in self.arranged() if key(unit) != id]
            at = position([key(unit) for unit in rest], before)
            await self._keep([*rest[:at], group, *rest[at:]])

    async def place(self, item: str, group: str | None, before: str | None = None) -> None:
        """Put an item into `group` before its item `before`, else at its end; without a
        group, out of the one it was in, and where the order counts, before the group or
        item `before`, else after the last."""
        await self.ready()
        self.require(item)
        async with self._lock:
            if group is not None:
                self.group(group)
            if before == item:
                return
            units = without(self.arranged(), [item])
            if group is not None:
                into = next(u for u in units if isinstance(u, Grouping) and u.id == group)
                at = position(into.members, before)
                members = [*into.members[:at], item, *into.members[at:]]
                changed = into.model_copy(update={"members": members})
                units = [changed if unit is into else unit for unit in units]
            elif self.ordered:
                at = position([key(unit) for unit in units], before)
                units = [*units[:at], item, *units[at:]]
            await self._keep(units)

    async def dissolve(self, id: str) -> None:
        """Remove a group; its items stay, where the order counts in its place."""
        await self.ready()
        async with self._lock:
            group = self.group(id)
            units = self.arranged()
            at = units.index(group)
            kept = group.members if self.ordered else []
            await self._keep([*units[:at], *kept, *units[at + 1 :]])

    async def _keep(self, units: list[Unit]) -> None:
        """Keep the groups and order, without the items that are gone; they count only once
        kept, and every page then learns of them."""
        there = set(self.known())
        units = [
            unit.model_copy(update={"members": [id for id in unit.members if id in there]})
            if isinstance(unit, Grouping)
            else unit
            for unit in units
            if isinstance(unit, Grouping) or unit in there
        ]
        if units == self.arranged():
            return

        def accept(_: None) -> None:
            self.units = units

        if self.data is None:
            accept(None)
        else:
            await self.writer.commit(partial(self._write, self.data, units), accept=accept)
        self.changed()

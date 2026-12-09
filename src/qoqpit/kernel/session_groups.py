"""The person's order of the sessions and plain terminals in the list, and the named groups
they put them in, kept by the kernel in `session-groups.json` (through item_groups.py) so
that every open page shows the same, and declared as `kernel.sessionGroups.*`, so that an
agent can read them and put its session into a group.

Every session and plain terminal is in the order once: in no group, or in one group. A new
one comes after the rest, or at the end of the group it was started in, and a fork right
after its original; an ended session keeps its place, and a removed session or an ended
plain terminal leaves it.
`kernel.sessions.list` keeps listing the oldest first.
"""

from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Protocol, TypeVar

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams, RpcError
from qoqpit.kernel.item_groups import (
    GroupChange,
    Grouping,
    GroupMove,
    GroupName,
    GroupRef,
    ItemGroups,
    key,
    without,
)
from qoqpit.kernel.plain_terminals import PlainTerminals
from qoqpit.kernel.sessions import Sessions

SESSION_GROUPS = "session-groups.json"
SESSION_GROUPS_CHANGED = "kernel.sessionGroups.changed"


class Started(Protocol):
    @property
    def id(self) -> str: ...


Info = TypeVar("Info", bound=Started)


class SessionGroup(ApiModel):
    id: str
    name: str
    open: bool = True
    """False while the group is folded."""
    sessions: list[str] = Field(default_factory=list)
    """The ids of its sessions and plain terminals, in the person's order."""


class SessionUnit(ApiModel):
    """A place in the list: a session or plain terminal in no group, or a group with its
    sessions."""

    session: str | None = None
    group: SessionGroup | None = None


class SessionGroups(ApiModel):
    units: list[SessionUnit]
    """Every session and plain terminal once, in the person's order."""


class SessionGroupCreate(ApiModel):
    name: GroupName
    sessions: list[str] = Field(default_factory=list)
    """Sessions or plain terminals to put in it, taken from where they were."""
    before: str | None = None
    """The group, or the session in no group, it goes before; without it, after the last."""


class SessionPlace(ApiModel):
    session: str
    """A session or a plain terminal."""
    group: str | None = None
    """The group the session goes into; without it, the session leaves its group."""
    before: str | None = None
    """In the group, the session it goes before; without a group, the group or the session
    in no group it goes before. Without it, after the last."""


@dataclass
class SessionGroupStore:
    sessions: Sessions
    terminals: PlainTerminals
    items: ItemGroups = field(init=False)

    def __post_init__(self) -> None:
        self.items = ItemGroups(
            self.sessions.data,
            SESSION_GROUPS,
            "sessions",
            "session",
            known=self.known,
            changed=lambda: self.sessions.publish(SESSION_GROUPS_CHANGED, self.arranged()),
            writer=self.sessions.writer,
            ordered=True,
        )

    def known(self) -> list[str]:
        records = self.sessions.records.values()
        sessions = [(r.created, r.id) for r in records if r.side is None]
        terminals = [(r.created, r.id) for r in self.terminals.records.values()]
        return [id for _, id in sorted(sessions + terminals)]

    def shown(self, group: Grouping) -> SessionGroup:
        return SessionGroup(id=group.id, name=group.name, open=group.open, sessions=group.members)

    def arranged(self) -> SessionGroups:
        return SessionGroups(
            units=[
                SessionUnit(group=self.shown(unit))
                if isinstance(unit, Grouping)
                else SessionUnit(session=unit)
                for unit in self.items.arranged()
            ]
        )

    async def start(self, group: str | None, started: Callable[[], Awaitable[Info]]) -> Info:
        """Start a session or plain terminal; with `group`, at the end of that group, unless
        the group has gone meanwhile or a start recovered by its key finds it there already."""
        if group is None:
            return await started()
        await self.items.ready()
        self.items.group(group)
        created = await started()
        with suppress(RpcError):
            if created.id not in self.items.group(group).members:
                await self.items.place(created.id, group)
        return created

    async def after(self, item: str, original: str) -> None:
        """Put the session `item` right after `original`, in its group or in none."""
        await self.items.ready()
        units = without(self.items.arranged(), [item])
        into = next((u for u in units if isinstance(u, Grouping) and original in u.members), None)
        order = [key(unit) for unit in units] if into is None else into.members
        if original not in order:
            return
        rest = order[order.index(original) + 1 :]
        await self.items.place(item, None if into is None else into.id, rest[0] if rest else None)


def declare_groups(
    kernel: Namespace, sessions: Sessions, terminals: PlainTerminals
) -> SessionGroupStore:
    groups = SessionGroupStore(sessions, terminals)
    items = groups.items
    kernel.topic(
        "sessionGroups.changed",
        SessionGroups,
        "The person's order of the sessions or their groups changed: every session and "
        "plain terminal once, in no group or in its group.",
    )

    @kernel.method("sessionGroups.list")
    async def list_groups(_params: NoParams) -> SessionGroups:
        """Every session and plain terminal once, in the person's order: one in no group,
        or a group with its sessions."""
        await items.ready()
        return groups.arranged()

    @kernel.method("sessionGroups.create", finish_on_disconnect=True)
    async def create(params: SessionGroupCreate) -> SessionGroup:
        """Make a group, with the sessions or plain terminals named taken from where they
        were."""
        return groups.shown(await items.create(params.name, params.sessions, params.before))

    @kernel.method("sessionGroups.change", finish_on_disconnect=True)
    async def change(params: GroupChange) -> SessionGroup:
        """Rename a group, or fold or unfold it."""
        return groups.shown(await items.change(params.id, name=params.name, opened=params.open))

    @kernel.method("sessionGroups.move", finish_on_disconnect=True)
    async def move(params: GroupMove) -> None:
        """Move a group before another group or a session in no group, or after the last."""
        await items.move(params.id, params.before)

    @kernel.method("sessionGroups.dissolve", finish_on_disconnect=True)
    async def dissolve(params: GroupRef) -> None:
        """Remove a group; its sessions stay, in its place."""
        await items.dissolve(params.id)

    @kernel.method("sessionGroups.place", finish_on_disconnect=True)
    async def place(params: SessionPlace) -> None:
        """Move a session or plain terminal to another place in the list: into a group, out
        of it, or before another session or group."""
        await items.place(params.session, params.group, params.before)

    return groups

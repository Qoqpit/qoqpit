"""The public API of plain terminals: `kernel.plainTerminals.*` and their events."""

from functools import partial

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.plain_terminals import (
    NewPlainTerminal,
    PlainTerminalBusy,
    PlainTerminalInfo,
    PlainTerminalRemoved,
    PlainTerminals,
)
from qoqpit.kernel.session_groups import SessionGroupStore
from qoqpit.kernel.session_records import Name


class PlainTerminalId(ApiModel):
    id: str


class PlainTerminalName(ApiModel):
    id: str
    name: Name


class PlainTerminalList(ApiModel):
    terminals: list[PlainTerminalInfo]


def declare(kernel: Namespace, terminals: PlainTerminals, groups: SessionGroupStore) -> None:
    kernel.topic(
        "plainTerminals.changed",
        PlainTerminalInfo,
        "A plain terminal was started or renamed.",
    )
    kernel.topic("plainTerminals.removed", PlainTerminalRemoved, "A plain terminal was ended.")

    @kernel.method("plainTerminals.start", finish_on_disconnect=True)
    async def start(params: NewPlainTerminal) -> PlainTerminalInfo:
        """Start a plain terminal: the place's login shell in the folder, with no agent.

        With `beside`, it takes that session's place and folder unless they are given. A
        place that runs each session in a container of its own worktree is refused. With
        `group`, it goes to the end of that group of the list (`kernel.sessionGroups`).
        """
        return await groups.start(params.group, partial(terminals.start, params))

    @kernel.method("plainTerminals.list")
    async def list_terminals(_params: NoParams) -> PlainTerminalList:
        """Every plain terminal, the oldest first."""
        return PlainTerminalList(terminals=terminals.listed())

    @kernel.method("plainTerminals.open", finish_on_disconnect=True)
    async def open_terminal(params: PlainTerminalId) -> PlainTerminalInfo:
        """Make sure its shell runs before watching it: a shell that is gone, as after its
        place started again, or that has ended, is started again, empty, in its folder."""
        return await terminals.open(params.id)

    @kernel.method("plainTerminals.busy")
    async def busy(params: PlainTerminalId) -> PlainTerminalBusy:
        """Whether a program its shell started still runs in it, as before ending it: None
        when the place could not say."""
        return await terminals.busy(params.id)

    @kernel.method("plainTerminals.rename", finish_on_disconnect=True)
    async def rename(params: PlainTerminalName) -> PlainTerminalInfo:
        """Rename a plain terminal."""
        return await terminals.rename(params.id, params.name)

    @kernel.method("plainTerminals.end", finish_on_disconnect=True)
    async def end(params: PlainTerminalId) -> None:
        """End its shell and what runs in it, and remove the plain terminal."""
        await terminals.end(params.id)

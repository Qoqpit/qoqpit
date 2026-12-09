"""Plain terminals: a shell in a folder of a place, with no agent, kept like a session.

Each is kept in `plain-terminals.json` of the data directory and runs in its place's
terminal named after its id, through the same start as `kernel.terminals.start`. Its shell
outlives the kernel while its place runs; opening one whose shell is gone, as after its
place started again, starts a new shell in the same folder. A plain terminal is not a
session: the agents' messages, usage and chats never see it.
"""

from collections import defaultdict
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import anyio
import anyio.to_thread

from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.data import DataWriter, KeptFiles
from qoqpit.kernel.full_folders import resolved
from qoqpit.kernel.places import (
    PLACES,
    Place,
    TerminalExistsError,
    TerminalFolderMissingError,
    TerminalProgramMissingError,
    TerminalSpec,
)
from qoqpit.kernel.record_files import Record, Remainder, load_records, save_records
from qoqpit.kernel.session_records import Name, default_name, now, refused
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.shell_children import children
from qoqpit.kernel.terminal_wire import TERMINAL_NOT_FOUND, TerminalRef, place_errors

FILE = "plain-terminals.json"
CHANGED = "kernel.plainTerminals.changed"
REMOVED = "kernel.plainTerminals.removed"
LABEL = "Terminal"
SHELL = ("sh", "-c", 'exec "${SHELL:-sh}" -l')
"""The place's own login shell, as tmux starts one, else `sh`."""
CONTAINER = (
    "this place runs each session in a container of its own Git worktree, "
    "so there is no container for a plain terminal"
)


class PlainTerminalRecord(Record):
    """What is kept of a plain terminal."""

    name: str
    place: str
    folder: str
    beside: str | None = None
    """The session it was opened beside, from that session's header."""
    created: datetime


class PlainTerminalInfo(ApiModel):
    id: str
    name: str
    place: str
    folder: str
    beside: str | None
    """The session it was opened beside, in that session's place and folder; None for one
    started by itself."""
    terminal: str
    """Its terminal in the place, for kernel.terminals.watch, send and resize."""
    created: datetime


class NewPlainTerminal(ApiModel):
    place: str | None = None
    """The place; without it, the place of the session it is opened beside."""
    folder: str | None = None
    """The folder the shell starts in; without it, the folder of the session it is opened
    beside, its worktree when it has one."""
    name: Name | None = None
    beside: str | None = None
    """A session that has not ended, whose place and folder it takes by default."""
    group: str | None = None
    """A group of the list (`kernel.sessionGroups`) it goes into, at its end."""


class PlainTerminalRemoved(ApiModel):
    id: str


class PlainTerminalBusy(ApiModel):
    busy: bool | None
    """Whether a program its shell started still runs; None when that could not be read."""
    programs: list[str]
    """Their names, as the place gives them."""


def load(data: Path) -> tuple[dict[str, PlainTerminalRecord], Remainder]:
    return load_records(data / FILE, "terminals", PlainTerminalRecord)


def save(
    data: Path, records: dict[str, PlainTerminalRecord], remaining: Remainder, files: KeptFiles
) -> None:
    save_records(data / FILE, "terminals", records, remaining, files)


def info(record: PlainTerminalRecord) -> PlainTerminalInfo:
    fields = record.model_dump(include=set(PlainTerminalInfo.model_fields))
    return PlainTerminalInfo(**fields, terminal=record.id)


@dataclass
class PlainTerminals:
    data: Path | None
    sessions: Sessions
    publish: Callable[[str, ApiModel], object]
    writer: DataWriter
    records: dict[str, PlainTerminalRecord] = field(default_factory=dict)
    _remaining: Remainder = field(default_factory=Remainder)
    _lock: anyio.Lock = field(default_factory=anyio.Lock)
    _opening: defaultdict[str, anyio.Lock] = field(default_factory=lambda: defaultdict(anyio.Lock))

    async def load(self) -> None:
        if self.data is not None:
            read = anyio.to_thread.run_sync(load, self.data)
            self.records, self._remaining = await read

    def listed(self) -> list[PlainTerminalInfo]:
        return [info(record) for record in sorted(self.records.values(), key=lambda r: r.created)]

    def record(self, id: str) -> PlainTerminalRecord:
        if (record := self.records.get(id)) is None:
            raise RpcError(INVALID_PARAMS, "Unknown plain terminal", {"id": id})
        return record

    async def _keep(self, records: dict[str, PlainTerminalRecord]) -> None:
        if (data := self.data) is None:
            self.records = records
            return

        def accept(_: None) -> None:
            self.records = records

        await self.writer.commit(
            lambda files: save(data, records, self._remaining, files), accept=accept
        )

    def _place(self, id: str) -> Place:
        place = self.sessions.sources.place(id)
        if isinstance(place, ContainerPlace):
            raise refused(CONTAINER, place=id)
        self.sessions.sources.require_place_running(id)
        return place

    def _where(self, params: NewPlainTerminal) -> tuple[str, str]:
        place, folder = params.place, params.folder
        if params.beside is not None:
            session = self.sessions.record(params.beside)
            if session.ended is not None:
                raise refused("the session has ended", id=session.id)
            place, folder = place or session.place, folder or session.folder
        if place is None or folder is None or not folder.strip():
            raise RpcError(INVALID_PARAMS, "A place and a folder are needed")
        return place, folder.strip()

    async def _shell(self, place: Place, record: PlainTerminalRecord) -> None:
        spec = TerminalSpec(record.id, SHELL, record.folder)
        try:
            await self.sessions.terminals.start_in(place, spec, None)
        except (TerminalFolderMissingError, TerminalProgramMissingError) as error:
            raise refused(f"the shell did not start: {error}", id=record.id) from error

    async def start(self, params: NewPlainTerminal) -> PlainTerminalInfo:
        """Start a shell in the folder of the place and keep it as a plain terminal."""
        place_id, folder = self._where(params)
        place = self._place(place_id)
        folder = await resolved(place, folder, place=place_id)
        taken = {record.name for record in self.records.values()}
        record = PlainTerminalRecord(
            id=f"terminal-{uuid4().hex[:16]}",
            name=params.name or default_name(LABEL, taken),
            place=place_id,
            folder=folder,
            beside=params.beside,
            created=now(),
        )
        with place_errors(place_id, record.id):
            await self._shell(place, record)
        try:
            async with self._lock:
                await self._keep({**self.records, record.id: record})
        except BaseException:
            with anyio.CancelScope(shield=True), suppress(RpcError):
                await self.sessions.terminals.end(TerminalRef(place=place_id, name=record.id))
            raise
        self.publish(CHANGED, info(record))
        return info(record)

    async def open(self, id: str) -> PlainTerminalInfo:
        """Make sure the plain terminal's shell runs: a shell that is gone or has ended is
        started again, empty, in the same folder."""
        record = self.record(id)
        place = self._place(record.place)
        async with self._opening[id]:
            self.record(id)  # an end that held the lock first has forgotten it
            with place_errors(record.place, id):
                found = {terminal.name: terminal for terminal in await place.terminals()}
                if (terminal := found.get(id)) is not None and terminal.alive:
                    return info(self.record(id))
                if terminal is not None:
                    await place.end(id)
                with suppress(TerminalExistsError):
                    await self._shell(place, self.record(id))
        return info(self.record(id))

    async def busy(self, id: str) -> PlainTerminalBusy:
        """Whether something the shell started still runs in it. A shell that is gone or
        has ended runs nothing."""
        record = self.record(id)
        place = self._place(record.place)
        with place_errors(record.place, id):
            found = {terminal.name: terminal for terminal in await place.terminals()}
        terminal = found.get(id)
        if terminal is None or not terminal.alive:
            return PlainTerminalBusy(busy=False, programs=[])
        programs = None if terminal.pid is None else await children(place, terminal.pid)
        if programs is None:
            return PlainTerminalBusy(busy=None, programs=[])
        return PlainTerminalBusy(busy=bool(programs), programs=programs)

    async def rename(self, id: str, name: Name) -> PlainTerminalInfo:
        async with self._lock:
            record = self.record(id).model_copy(update={"name": name})
            await self._keep({**self.records, id: record})
        self.publish(CHANGED, info(record))
        return info(record)

    async def end(self, id: str) -> None:
        """End the shell and what runs in it, and forget the plain terminal. A place that
        is gone, or a machine that is not running, holds no shell to end. It holds the
        lock an open holds, so no open starts a shell for a plain terminal being ended."""
        record = self.record(id)
        async with self._opening[id]:
            if id not in self.records:
                return  # an end that held the lock first has ended it
            contribution = self.sessions.contributions.of(PLACES).get(record.place)
            if contribution is not None and not self.sessions.sources.offline(
                contribution.implementation
            ):
                try:
                    await self.sessions.terminals.end(TerminalRef(place=record.place, name=id))
                except RpcError as error:
                    if error.code != TERMINAL_NOT_FOUND:
                        raise
            async with self._lock:
                records = dict(self.records)
                records.pop(id, None)
                await self._keep(records)
            self._opening.pop(id, None)
        self.publish(REMOVED, PlainTerminalRemoved(id=id))

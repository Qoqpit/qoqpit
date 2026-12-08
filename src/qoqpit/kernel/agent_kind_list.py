"""The kinds of agents a session can start in: those the enabled plugins give, and the
person's own, Markdown files in the `agent-kinds` folder of the data directory.

The person's folder is read again whenever a file in it changes, without a restart:
on every request for the kinds, and every `WATCH_INTERVAL` seconds while the kernel
runs, so that `kernel.agentKinds.changed` follows it. A file that is not a valid kind
is listed as failed with the reason, and the others work.
"""

import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import anyio
import anyio.to_thread
from pydantic import Field

from qoqpit.kernel.agent_kinds import (
    AGENT_KINDS,
    FOLDER_FILE,
    ID,
    AgentKind,
    AgentKindIcon,
    MarkdownAgentKind,
)
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, ApiModel, RpcError
from qoqpit.kernel.kinds import Contributions

log = logging.getLogger(__name__)

OWN_FOLDER = "agent-kinds"
"""The person's own kinds, in the data directory."""
WATCH_INTERVAL = 1.0
CHANGED = "kernel.agentKinds.changed"

AgentKindState = Literal["ready", "failed"]
Seen = tuple[tuple[str, int, int], ...]
"""Every file of the person's folder, with the time it changed and its size."""


class AgentKindInfo(ApiModel):
    id: str
    """For a file that failed before its id was known, the name it would take."""
    name: str
    description: str
    use: str
    """When to use the kind."""
    harness: str | None
    """The harness a session of the kind starts in when none is named."""
    icon: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """The name of its icon among those the page ships; absent for the plain icon."""
    plugin: str | None
    """The plugin that gives it; None for the person's own."""
    file: str | None
    """The person's own kind's file."""
    state: AgentKindState
    reason: str | None = None
    """Why it failed."""


class AgentKindList(ApiModel):
    agent_kinds: list[AgentKindInfo]


@dataclass(frozen=True)
class Entry:
    info: AgentKindInfo
    kind: AgentKind | None
    """None for a kind that failed."""


def _files(folder: Path) -> list[Path]:
    """The kinds' files of the person's folder: its Markdown files and its folders'
    `AGENT.md`."""
    if not folder.is_dir():
        return []
    single = [path for path in folder.glob("*.md") if path.is_file()]
    return sorted(single + [path for path in folder.glob(f"*/{FOLDER_FILE}") if path.is_file()])


def _seen(folder: Path) -> Seen:
    seen = []
    for path in folder.rglob("*") if folder.is_dir() else ():
        with suppress(FileNotFoundError):
            stat = path.stat()
            seen.append((str(path), stat.st_mtime_ns, stat.st_size))
    return tuple(sorted(seen))


def _read(path: Path) -> MarkdownAgentKind | str:
    try:
        return MarkdownAgentKind.read(path)
    except (ValueError, OSError) as error:
        return str(error)


def _failed(path: Path, reason: str) -> Entry:
    name = path.parent.name if path.name == FOLDER_FILE else path.stem
    info = AgentKindInfo(
        id=name,
        name=name,
        description="",
        use="",
        harness=None,
        plugin=None,
        file=str(path),
        state="failed",
        reason=reason,
    )
    return Entry(info, None)


def _icon(kind: AgentKind) -> str | None:
    icon = kind.icon if isinstance(kind, AgentKindIcon) else None
    return icon if isinstance(icon, str) and ID.fullmatch(icon) else None


def _entry(kind: AgentKind, plugin: str | None, file: str | None) -> Entry:
    info = AgentKindInfo(
        id=kind.id,
        name=kind.name,
        description=kind.description,
        use=kind.use,
        harness=kind.harness,
        icon=_icon(kind),
        plugin=plugin,
        file=file,
        state="ready",
    )
    return Entry(info, kind)


class AgentKinds:
    """Every kind of agent, the plugins' and the person's."""

    def __init__(
        self,
        data: Path | None,
        contributions: Contributions,
        publish: Callable[[str, ApiModel], object],
    ) -> None:
        self.folder = None if data is None else data / OWN_FOLDER
        self._contributions = contributions
        self._publish = publish
        self._seen: Seen = ()
        self._own: list[tuple[Path, MarkdownAgentKind | str]] = []
        self._listed: AgentKindList | None = None
        self._lock = anyio.Lock()

    async def refresh(self) -> list[Entry]:
        """Read the person's folder again when it changed; publish the list when it differs
        from the one last read."""
        async with self._lock:
            if self.folder is not None:
                seen = await anyio.to_thread.run_sync(_seen, self.folder)
                if seen != self._seen:
                    self._own = await anyio.to_thread.run_sync(self._read_own, self.folder)
                    self._seen = seen
            entries = self._entries()
            listed = AgentKindList(agent_kinds=[entry.info for entry in entries])
            if listed != self._listed:
                if self._listed is not None:
                    self._publish(CHANGED, listed)
                self._listed = listed
            return entries

    @staticmethod
    def _read_own(folder: Path) -> list[tuple[Path, MarkdownAgentKind | str]]:
        return [(path, _read(path)) for path in _files(folder)]

    def _entries(self) -> list[Entry]:
        given = {
            id: _entry(c.implementation, c.plugin, None)
            for id, c in self._contributions.of(AGENT_KINDS).items()
        }
        entries, own = list(given.values()), dict[str, Path]()
        for path, kind in self._own:
            if isinstance(kind, str):
                entries.append(_failed(path, kind))
            elif kind.id in given:
                plugin = given[kind.id].info.plugin
                entries.append(_failed(path, f"the id {kind.id} is already given by {plugin}"))
            elif kind.id in own:
                entries.append(
                    _failed(path, f"the id {kind.id} is already given by {own[kind.id]}")
                )
            else:
                own[kind.id] = path
                entries.append(_entry(kind, None, str(path)))
        return sorted(entries, key=lambda entry: (entry.info.id, entry.info.state != "ready"))

    async def entry(self, id: str) -> Entry:
        """The kind `id`, ready or failed; INVALID_PARAMS when there is none."""
        for entry in await self.refresh():
            if entry.info.id == id:
                return entry
        raise RpcError(INVALID_PARAMS, "Unknown agent kind", {"kind": id})

    async def ready(self, id: str) -> AgentKind:
        """The kind `id`; refused when it failed."""
        entry = await self.entry(id)
        if entry.kind is None:
            reason = f"the agent kind {id} failed: {entry.info.reason}"
            raise RpcError(REFUSED, "Refused", {"reason": reason, "kind": id})
        return entry.kind

    async def watch(self, interval: float = WATCH_INTERVAL) -> None:
        """Follow the person's folder until cancelled."""
        while True:
            try:
                await self.refresh()
            except OSError as error:
                log.warning("the agent kinds in %s could not be read: %s", self.folder, error)
            await anyio.sleep(interval)

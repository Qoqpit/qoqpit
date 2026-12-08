"""The problems the page signs by Settings: a plugin that failed to load, a place of work
that cannot be reached while its machine runs, and the kernel's own, such as a backup that
failed. Each names the Settings page that shows it."""

import hashlib
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.places import PlaceState
from qoqpit.kernel.plugins import PluginInfo

Source = Literal["kernel", "plugin", "place"]


class Problem(ApiModel):
    source: Source
    id: str
    """The plugin's or the place's id, or the kernel's name for its own problem."""
    title: str
    reason: str | None = None
    page: str
    """The Settings page that shows it: "plugins", "backups", or a plugin's own."""


class ProblemList(ApiModel):
    problems: list[Problem]


class PageVersion(ApiModel):
    version: str
    """Changes whenever a file of the page on the server changes."""


def plugin_problems(plugins: Iterable[PluginInfo]) -> list[Problem]:
    return [
        Problem(
            source="plugin",
            id=plugin.id,
            title=f"The plugin {plugin.name} failed to load",
            reason=plugin.reason,
            page="plugins",
        )
        for plugin in plugins
        if plugin.state == "failed"
    ]


def place_problems(
    states: Mapping[str, PlaceState], places: Mapping[str, tuple[str, str]], resting: set[str]
) -> list[Problem]:
    """The places that cannot be reached, among `places` (id: its name and its plugin),
    leaving out those whose machine is not meant to run (`resting`)."""
    return [
        Problem(
            source="place",
            id=id,
            title=f"{places[id][0]} cannot be reached",
            reason=state.reason,
            page=places[id][1],
        )
        for id, state in sorted(states.items())
        if not state.reachable and id in places and id not in resting
    ]


def backup_problems(failure: str | None) -> list[Problem]:
    if failure is None:
        return []
    return [
        Problem(
            source="kernel",
            id="backup",
            title="The last backup failed",
            reason=failure,
            page="backups",
        )
    ]


def page_version(folder: Path) -> str:
    """A digest of the page's files: their paths, sizes and times of change."""
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            stat = path.stat()
            digest.update(
                f"{path.relative_to(folder)}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode()
            )
    return digest.hexdigest()[:16]

"""Screens: what a plugin shows in the page, each in a frame of its own.

A screen is declared in the plugin's manifest, among the plugin's static files:

    static = "web"

    [[contributes.screens.entries]]
    id = "board"
    title = "Board"
    icon = "board.svg"
    place = "sidebar"
    entry = "board.html"

`place` is `sidebar`, a tab in the sidebar that opens the screen in the main area, or
`session`, a view of the chosen session beside its chat. The kernel serves the static
files at `/plugins/<plugin id>/` while the plugin is enabled; the page shows a screen in a
sandboxed frame, and the screen reaches the kernel only through the client module at
`CLIENT`, which passes its requests through the page.
"""

import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.kinds import Contributions, Kind

ID = re.compile(r"[a-z][a-z0-9-]*")
TITLE_LIMIT = 40
CLIENT = "/screen-client.js"
"""The address of the client module a screen imports; the page serves it."""
FILES = "/plugins/"
"""Where the kernel serves each plugin's static files: `/plugins/<plugin id>/<path>`."""
SITE = re.compile(
    r"https://[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*(:\d{1,5})?"
)
"""An outside site a plugin's screens may load from: `https://host[:port]`, nothing more."""
MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
}
"""The only static files served, by suffix, with the type they are served as."""

Where = Literal["sidebar", "session"]


@runtime_checkable
class Screen(Protocol):
    """A screen of a plugin.

    `id` is lowercase letters, digits and dashes, unique among every plugin's screens.
    `title` is one line of at most 40 characters. `icon` is the path of an SVG drawing
    among the plugin's static files, drawn in the colour of the text, or None. `place` is
    where it appears. `entry` is the path of the HTML file the frame opens, among the
    plugin's static files.
    """

    @property
    def id(self) -> str: ...

    @property
    def title(self) -> str: ...

    @property
    def icon(self) -> str | None: ...

    @property
    def place(self) -> Where: ...

    @property
    def entry(self) -> str: ...


def static_file(folder: Path, path: str) -> Path | None:
    """The file at the relative `path` among the static files in `folder`, when it is one
    that is served: inside the folder with links followed, and of a served type."""
    relative = PurePosixPath(path)
    if relative.is_absolute() or ".." in relative.parts or relative.suffix not in MEDIA_TYPES:
        return None
    file = folder / relative
    if not file.resolve().is_relative_to(folder.resolve()) or not file.is_file():
        return None
    return file


def _among(files: Path | None, path: str, suffix: str) -> str:
    if PurePosixPath(path).suffix != suffix:
        raise ValueError(f"{path!r} is not a {suffix} file")
    if files is None:
        raise ValueError("a screen needs the plugin's static files; name them with static")
    if static_file(files, path) is None:
        raise ValueError(f"{path!r} is not a file among the static files")
    return path


class DeclaredScreen(BaseModel):
    """A screen as the manifest declares it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=f"^{ID.pattern}$")
    title: str = Field(min_length=1, max_length=TITLE_LIMIT, pattern=r"^[^\n]+$")
    icon: str | None = None
    place: Where
    entry: str

    @field_validator("title")
    @classmethod
    def _not_blank(cls, title: str) -> str:
        if not title.strip():
            raise ValueError("the title is blank")
        return title


def read_entry(entry: dict[str, Any], files: Path | None) -> DeclaredScreen:
    screen = DeclaredScreen.model_validate(entry)
    _among(files, screen.entry, ".html")
    if screen.icon is not None:
        _among(files, screen.icon, ".svg")
    return screen


SCREENS: Kind[Screen] = Kind(
    name="screens", interface=Screen, id_of=lambda screen: screen.id, from_entry=read_entry
)


def address(plugin: str, path: str) -> str:
    return f"{FILES}{plugin}/{path}"


class ScreenInfo(ApiModel):
    id: str
    plugin: str
    title: str
    place: Where
    address: str
    """Where the kernel serves the screen's entry file."""
    icon: str | None
    """Where the kernel serves its icon, or None."""


class ScreenList(ApiModel):
    screens: list[ScreenInfo]


def declare(kernel: Namespace, contributions: Contributions) -> None:
    @kernel.method("screens.list")
    async def list_screens(_params: NoParams) -> ScreenList:
        """The screens of the enabled plugins, by id; kernel.plugins.changed tells when
        they may have changed."""
        screens = [
            ScreenInfo(
                id=id,
                plugin=contribution.plugin,
                title=contribution.implementation.title,
                place=contribution.implementation.place,
                address=address(contribution.plugin, contribution.implementation.entry),
                icon=None
                if contribution.implementation.icon is None
                else address(contribution.plugin, contribution.implementation.icon),
            )
            for id, contribution in sorted(contributions.of(SCREENS).items())
        ]
        return ScreenList(screens=screens)

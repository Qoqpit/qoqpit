"""Read directory names using the same computer and account as a session."""

from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from pydantic import ValidationError

from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, Namespace, RpcError
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_placement import worktree_host
from qoqpit.kernel.session_records import refused

if TYPE_CHECKING:
    from qoqpit.kernel.session_sources import SessionSources

# Run on the place with argv passed separately from this fixed program.
LIST_FOLDERS = """
import json
import os
import sys
from pathlib import Path

def location(name, path):
    return {"name": name, "path": str(path)}

def folders_at(folder):
    with os.scandir(folder) as entries:
        if not os.access(folder, os.X_OK):
            raise PermissionError
        for entry in entries:
            try:
                entry.name.encode("utf-8")
                if entry.is_dir():
                    yield entry.name
            except (OSError, UnicodeError):
                continue

def starting_locations():
    home, root = Path.home(), Path('/')
    shared = Path('/workspaces')
    workspace = Path.cwd()
    if workspace in (home, root):
        workspace = shared
    locations = []
    seen = set()
    for name, path in (("Workspace", workspace), ("Home", home),
                       ("Hosted workspaces", shared), ("File system", root)):
        if path not in seen and path.is_dir() and os.access(path, os.R_OK | os.X_OK):
            locations.append(location(name, path))
            seen.add(path)
    return locations

try:
    locations = starting_locations()
    folder = Path(sys.argv[1] or locations[0]["path"])
    children = [location(name, folder / name) for name in sorted(folders_at(folder))]
except (FileNotFoundError, NotADirectoryError):
    sys.exit(2)
except PermissionError:
    sys.exit(3)
except (OSError, IndexError):
    sys.exit(4)
parent = None if folder.parent == folder else str(folder.parent)
print(json.dumps(dict(folder=str(folder), parent=parent, locations=locations, children=children)))
"""


class BrowseFolders(ApiModel):
    place: str
    folder: str | None = None
    """An absolute path on the computer, or its preferred starting location."""


class FolderLocation(ApiModel):
    name: str
    path: str


class FolderContents(ApiModel):
    folder: str
    parent: str | None
    locations: list[FolderLocation]
    children: list[FolderLocation]


class PlaceFolders(FolderContents):
    computer: str


FOLDER_ERRORS = {
    2: "the folder no longer exists or is no longer a directory",
    3: "the computer's account cannot access this folder",
    4: "the computer could not read this folder",
}


async def browse_folders(host: Place, params: BrowseFolders) -> PlaceFolders:
    folder = params.folder
    if folder is not None and ("\0" in folder or not PurePosixPath(folder).is_absolute()):
        raise RpcError(INVALID_PARAMS, "Expected an absolute folder path", {"place": params.place})
    try:
        result = await host.run(["python3", "-I", "-c", LIST_FOLDERS, folder or ""], time_limit=5)
    except (OSError, PlaceError) as error:
        raise refused(str(error), place=params.place, folder=folder or "") from None
    if result.exit_code != 0:
        reason = (
            "the computer took too long to read folders"
            if result.timed_out
            else FOLDER_ERRORS.get(result.exit_code or -1, "the computer could not list folders")
        )
        raise refused(reason, place=params.place, folder=folder or "")
    try:
        contents = FolderContents.model_validate_json(result.stdout)
    except ValidationError:
        raise refused("the computer did not return folders", place=params.place) from None
    return PlaceFolders(
        computer=host.name,
        folder=contents.folder,
        parent=contents.parent,
        locations=contents.locations,
        children=contents.children,
    )


def declare_folders(kernel: Namespace, sources: "SessionSources") -> None:
    @kernel.method("places.folders")
    async def folders(params: BrowseFolders) -> PlaceFolders:
        """List child directories and starting locations on the place's repository host."""
        place = sources.place(params.place)
        sources.require_place_running(place.id)
        return await browse_folders(worktree_host(place), params)

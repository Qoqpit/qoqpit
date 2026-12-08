"""Select the kernel and plugin files that are kept in a copy."""

import json
import os
import stat
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path, PurePosixPath

from qoqpit.kernel.copy_destinations import MAX_COPY_FILE_BYTES, CopyFile, CopySnapshot
from qoqpit.kernel.data_format import FORMAT_FILE
from qoqpit.kernel.native_archives import archive_path
from qoqpit.kernel.note_records import DELETED, NOTES, VERSIONS
from qoqpit.kernel.settings import SECRETS_FILE

MAX_BYTES = MAX_COPY_FILE_BYTES
_FILES = {
    "settings.json",
    "sessions.json",
    "plain-terminals.json",
    "messages.json",
    DELETED,
    FORMAT_FILE,
}
_DIRECTORIES = {
    "agent-kinds",
    "agent-kind-versions",
    "chats",
    NOTES,
    VERSIONS,
    "plugins",
    "usage",
}
_PRIVATE = {SECRETS_FILE, "message-key", "auth.json", "credentials.json", "tmux.sock"}
_KEPT_ENTRY_PARTS = 4
SECRETS = PurePosixPath(SECRETS_FILE)


def _excluded(part: str) -> bool:
    name = part.casefold()
    return (
        name.startswith(".")
        or name == "__pycache__"
        or "unreadable" in name.split(".")
        or any(name == private or name.startswith(private + ".") for private in _PRIVATE)
    )


def included(path: PurePosixPath) -> bool:
    parts = path.parts
    if not parts or path.is_absolute():
        return False
    if any(_excluded(part) for part in parts):
        return False
    root = parts[0]
    if len(parts) == 1:
        return root in _FILES
    if root == "plugin-data":
        return len(parts) == _KEPT_ENTRY_PARTS and parts[2] == "kept"
    return root in _DIRECTORIES


def private_file(path: PurePosixPath) -> bool:
    return path == SECRETS or path == archive_path(path.stem)


def _roots(folder: Path) -> Iterator[Path]:
    for name in sorted(_FILES | _DIRECTORIES):
        yield folder / name
    plugins = folder / "plugin-data"
    if stat.S_ISDIR(_mode(plugins)):
        for plugin in sorted(plugins.iterdir()):
            if stat.S_ISDIR(_mode(plugin)):
                yield plugin / "kept"


def _mode(path: Path) -> int:
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return 0


def _walk_error(error: OSError) -> None:
    if not isinstance(error, FileNotFoundError):
        raise error


def _paths(folder: Path) -> Iterator[Path]:
    for path in _roots(folder):
        mode = _mode(path)
        if stat.S_ISREG(mode):
            yield path
        elif stat.S_ISDIR(mode):
            for root, folders, names in path.walk(on_error=_walk_error, follow_symlinks=False):
                folders[:] = [name for name in folders if not _excluded(name)]
                yield from (root / name for name in names)


def _read(path: Path) -> CopyFile | None:
    with suppress(FileNotFoundError):
        if not stat.S_ISREG(_mode(path)):
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(fd)
            if stat.S_ISREG(info.st_mode):
                return CopyFile(file.read(MAX_BYTES + 1), bool(info.st_mode & stat.S_IXUSR))
    return None


def kept_secrets(folder: Path) -> CopyFile | None:
    return _read(folder / SECRETS)


def _note_version(file: CopyFile) -> int | None:
    with suppress(ValueError, TypeError, KeyError):
        version = json.loads(file.content)["version"]
        if type(version) is int:
            return version
    return None


def _discard_unpublished_versions(
    files: dict[PurePosixPath, CopyFile], omitted: list[PurePosixPath]
) -> None:
    """A failed note write can leave a version ahead of the current note."""
    notes, versions = PurePosixPath(NOTES), PurePosixPath(VERSIONS)
    current = {name: _note_version(file) for name, file in files.items() if name.parent == notes}
    too_large = set(omitted)
    for path in tuple(files):
        if path.parent.parent == versions and path.suffix == ".json" and path.stem.isdecimal():
            note = notes / f"{path.parent.name}.json"
            version = current.get(note)
            if (note not in current and note not in too_large) or (
                version is not None and int(path.stem) > version
            ):
                del files[path]


def collect(folder: Path, installation: str) -> CopySnapshot:
    files = {}
    omitted = []
    for path in _paths(folder):
        name = PurePosixPath(path.relative_to(folder).as_posix())
        if included(name) and (file := _read(path)) is not None:
            if len(file.content) > MAX_BYTES:
                omitted.append(name)
            else:
                files[name] = file
    _discard_unpublished_versions(files, omitted)
    return CopySnapshot(installation, files, tuple(sorted(omitted)))

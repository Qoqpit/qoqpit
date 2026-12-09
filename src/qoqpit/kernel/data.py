"""The one directory where the kernel keeps its data."""

import json
import logging
import os
import shutil
import tempfile
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
from pydantic import BaseModel

from qoqpit.kernel.identity_files import identity

log = logging.getLogger(__name__)

DATA_DIR_VARIABLE = "QOQPIT_HOME"


class KeptFiles:
    """Files successfully changed by one write operation in a worker thread."""

    def __init__(self) -> None:
        self.changed: list[Path] = []

    def json(self, path: Path, content: dict[str, Any]) -> None:
        write_json(path, content)
        self.changed.append(path)

    def raw(self, path: Path, content: bytes) -> None:
        write_bytes(path, content)
        self.changed.append(path)

    def new_json(self, path: Path, content: dict[str, Any]) -> None:
        if not path.exists():
            self.json(path, content)

    def identity[T](
        self, path: Path, parse: Callable[[str], T | None], make: Callable[[], str] | None
    ) -> T | None:
        value, made = identity(path, parse, make)
        if made:
            self.changed.append(path)
        return value

    def append(self, path: Path, lines: Iterable[bytes]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as file:
            if file.tell():
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":
                    file.write(b"\n")
            file.writelines(lines)
            file.flush()
            os.fsync(file.fileno())
        self.changed.append(path)

    def remove(self, path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            return
        self.changed.append(path)

    def remove_tree(self, folder: Path) -> None:
        if folder.is_symlink():
            return
        paths = [root / name for root, _, names in folder.walk() for name in names]
        shutil.rmtree(folder, ignore_errors=True)
        for path in paths:
            with suppress(OSError):
                if not path.exists(follow_symlinks=False):
                    self.changed.append(path)


class DataWriter:
    """Keep data before replacing its in-memory state, under the caller's lock."""

    def __init__(self, changed: Callable[[Path], None] | None = None) -> None:
        self._listeners = [] if changed is None else [changed]
        self._generation = 0
        self._writing = 0

    def listen(self, changed: Callable[[Path], None]) -> None:
        self._listeners.append(changed)

    def generation(self) -> int | None:
        """The current generation while no store is in the middle of a write."""
        return None if self._writing else self._generation

    async def commit[T](
        self, write: Callable[[KeptFiles], T], *, accept: Callable[[T], None] | None = None
    ) -> T:
        files = KeptFiles()
        self._writing += 1
        self._generation += 1
        with anyio.CancelScope(shield=True):
            try:
                result = await anyio.to_thread.run_sync(write, files)
                if accept is not None:
                    accept(result)
            finally:
                self._writing -= 1
                self._notify(files.changed)
        return result

    def _notify(self, paths: list[Path]) -> None:
        for path in paths:
            for changed in self._listeners:
                try:
                    changed(path)
                except Exception:
                    log.exception("could not notify a change to kept data at %s", path)


def data_dir() -> Path:
    """The data directory: `QOQPIT_HOME` when set, else `~/.qoqpit`."""
    value = os.environ.get(DATA_DIR_VARIABLE)
    if value:
        return Path(value).expanduser().absolute()
    return Path.home() / ".qoqpit"


def read_object(path: Path) -> dict[str, Any]:
    """A JSON object kept in `path`, or an empty object when the file is absent."""
    try:
        content = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(content, dict):
        raise TypeError("the file holds no JSON object")
    return content


def keep_unreadable(path: Path, *, move: bool = True) -> None:
    """Keep a bad file aside without replacing an earlier one."""
    aside = path.with_name(path.name + ".unreadable")
    number = 1
    while True:
        try:
            aside.hardlink_to(path)
        except FileExistsError:
            number += 1
            aside = path.with_name(f"{path.name}.unreadable.{number}")
        else:
            if move:
                path.unlink()
            log.warning("%s is unreadable; it was kept as %s", path, aside.name)
            return


def read_json(path: Path) -> dict[str, Any]:
    """Read an object, preserving a malformed file aside before starting afresh."""
    try:
        return read_object(path)
    except (TypeError, ValueError):
        keep_unreadable(path)
        return {}


def stored_fields(model: BaseModel) -> dict[str, Any]:
    """The known and unknown JSON fields of a model loaded from disk."""
    known: dict[str, Any] = model.model_dump(mode="json")
    return {**known, **_with_new_fields(model, known)}


def _with_new_fields(value: Any, known: Any) -> Any:
    if isinstance(value, BaseModel):
        result = dict(value.model_extra or {})
        for name, info in type(value).model_fields.items():
            key = info.serialization_alias or name
            if key in known:
                result[key] = _with_new_fields(getattr(value, name), known[key])
        return {**known, **result}
    if is_dataclass(value) and not isinstance(value, type):
        names = {field.name for field in fields(value)}
        extra = {key: item for key, item in vars(value).items() if key not in names}
        return {**extra, **known}
    if isinstance(value, dict):
        return {key: _with_new_fields(value[key], item) for key, item in known.items()}
    if isinstance(value, (list, tuple)):
        return [_with_new_fields(item, encoded) for item, encoded in zip(value, known, strict=True)]
    return known


def write_json(path: Path, content: dict[str, Any]) -> None:
    """Replace `path` with `content` as a whole: a reader sees the old file or the new one."""
    write_bytes(path, json.dumps(content, indent=2, sort_keys=True).encode())


def write_bytes(path: Path, content: bytes) -> None:
    """Replace `path` with `content` as a whole: a reader sees the old file or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)

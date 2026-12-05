"""The one directory where the kernel keeps its data."""

import json
import logging
import os
import tempfile
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

log = logging.getLogger(__name__)

DATA_DIR_VARIABLE = "QOQPIT_HOME"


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
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(content, file, indent=2, sort_keys=True)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def keep_new_json(path: Path, content: dict[str, Any]) -> None:
    """Keep a snapshot only once, leaving the fields another kernel wrote in it."""
    if not path.exists():
        write_json(path, content)

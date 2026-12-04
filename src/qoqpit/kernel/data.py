"""The one directory where the kernel keeps its data."""

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DATA_DIR_VARIABLE = "QOQPIT_HOME"


def data_dir() -> Path:
    """The data directory: `QOQPIT_HOME` when set, else `~/.qoqpit`."""
    value = os.environ.get(DATA_DIR_VARIABLE)
    if value:
        return Path(value).expanduser().absolute()
    return Path.home() / ".qoqpit"


def read_json(path: Path) -> dict[str, Any]:
    """A JSON object kept in `path`; empty when there is none. A file that holds no JSON
    object is moved aside to `<name>.unreadable`, so that it is not overwritten."""
    try:
        content = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    except ValueError:
        content = None
    if isinstance(content, dict):
        return content
    aside = path.with_name(path.name + ".unreadable")
    path.replace(aside)
    log.warning("%s holds no JSON object; it was moved to %s", path, aside.name)
    return {}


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

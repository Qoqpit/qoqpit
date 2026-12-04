"""The one directory where the kernel keeps its data."""

import os
from pathlib import Path

DATA_DIR_VARIABLE = "QOQPIT_HOME"


def data_dir() -> Path:
    """The data directory: `QOQPIT_HOME` when set, else `~/.qoqpit`."""
    value = os.environ.get(DATA_DIR_VARIABLE)
    if value:
        return Path(value).expanduser().absolute()
    return Path.home() / ".qoqpit"

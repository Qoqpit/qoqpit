"""Where this kernel runs (`kernel.whereabouts`): the code it was loaded from, the Python
that runs it, its data folder, its log and its address, for an agent that looks after
Qoqpit itself, such as the Qoqpit engineer. It reads nothing secret and changes nothing."""

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import anyio.to_thread

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.session_records import now

if TYPE_CHECKING:
    from qoqpit.kernel.core import Kernel

CODE = Path(__file__).parents[1]
"""The `qoqpit` package this kernel runs."""
STANDARD_ERROR = Path("/proc/self/fd/2")


class Whereabouts(ApiModel):
    version: str
    pid: int
    """This kernel's process."""
    started: datetime
    """When this kernel started; a kernel started before a change was delivered runs the
    code from before it."""
    python: str
    """The Python program that runs it."""
    code: str
    """The folder of the `qoqpit` package it was loaded from."""
    repository: str | None
    """The Git checkout that holds that folder; None for an installed package."""
    data: str | None
    """Its data folder; None for a kernel that keeps everything in memory."""
    log: str | None
    """The file its standard error, its log, is written to; None when it goes to a terminal,
    a pipe or a service's journal, or where the system does not say."""
    api: str | None
    """The address of its API, once it is served."""


def _repository(folder: Path) -> str | None:
    found = next((path for path in [folder, *folder.parents] if (path / ".git").exists()), None)
    return None if found is None else str(found)


def _log() -> str | None:
    try:
        target = Path(os.readlink(STANDARD_ERROR))
    except OSError:
        return None
    return str(target) if target.is_file() else None


def declare(namespace: Namespace, kernel: "Kernel") -> None:
    started = now()

    @namespace.method("whereabouts")
    async def whereabouts(_params: NoParams) -> Whereabouts:
        """Where this kernel runs: its version, process, start, Python, code with the Git
        checkout holding it, data folder, log file and API address. Reads nothing secret and
        changes nothing."""
        repository = await anyio.to_thread.run_sync(_repository, CODE)
        log = await anyio.to_thread.run_sync(_log)
        return Whereabouts(
            version=kernel.info.version,
            pid=os.getpid(),
            started=started,
            python=sys.executable,
            code=str(CODE),
            repository=repository,
            data=None if kernel.data is None else str(kernel.data),
            log=log,
            api=kernel.messages.address,
        )

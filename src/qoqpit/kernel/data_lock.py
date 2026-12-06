"""Exclusive ownership of the data directory by a serving kernel."""

import errno
import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

LOCK_FILE = ".kernel.lock"


class DataFolderInUseError(RuntimeError):
    """Another kernel holds the data folder's lock."""


@contextmanager
def own_data_folder(data: Path) -> Iterator[BinaryIO]:
    """Keep the same lock file and let the OS release its lock on exit."""
    data.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(data / LOCK_FILE, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+b", buffering=0) as lock:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            owner = lock.readline(32).strip()
            detail = f" (reported kernel PID {owner.decode('ascii')})" if owner.isdigit() else ""
            raise DataFolderInUseError(
                f"Qoqpit data folder {data} is already in use{detail}."
            ) from None

        yield lock


def report_owner(lock: BinaryIO) -> None:
    """Record the serving PID for refusal messages."""
    lock.write(f"{os.getpid()}\n".encode("ascii"))
    lock.truncate()

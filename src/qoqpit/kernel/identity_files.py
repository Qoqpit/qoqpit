"""Whole, owner-only identity files that survive an interrupted first write."""

import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import Lock

if os.name == "posix":
    import fcntl

_LOCK = Lock()


def _read[T](path: Path, parse: Callable[[str], T | None]) -> T | None:
    try:
        value = path.read_text(encoding="ascii")
    except (FileNotFoundError, UnicodeDecodeError):
        return None
    return parse(value)


@contextmanager
def _repair_lock(folder: Path) -> Iterator[None]:
    if os.name != "posix":
        with _LOCK:
            yield
        return
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def identity[T](
    path: Path, parse: Callable[[str], T | None], make: Callable[[], str] | None
) -> tuple[T | None, bool]:
    """Read an identity, reporting whether a new complete value was installed."""
    parsed = _read(path, parse)
    if parsed is not None or make is None:
        return parsed, False
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _repair_lock(path.parent):
        parsed = _read(path, parse)
        if parsed is not None:
            return parsed, False
        value = make()
        parsed = parse(value)
        if parsed is None:
            raise ValueError("a new identity must be complete")
        descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "w", encoding="ascii") as file:
                file.write(value)
                file.flush()
                os.fsync(file.fileno())
            try:
                path.hardlink_to(temporary)
            except FileExistsError:
                winner = _read(path, parse)
                if winner is not None:
                    return winner, False
                temporary.replace(path)
        finally:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
        return parsed, True

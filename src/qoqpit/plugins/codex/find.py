"""Print the newest top-level TUI rollout the pane's own Codex has opened for writing."""

import json
import os
import re
import stat
import sys
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from uuid import UUID

PROC = Path("/proc")
BINARY = re.compile(r"codex(?:-(?:x86_64|aarch64)-.*)?")


def check_proc() -> None:
    if sys.platform != "linux" or not all(
        (PROC / "self" / name).is_dir() for name in ("fd", "fdinfo")
    ):
        sys.exit("Codex transcript discovery needs Linux with readable /proc file descriptors")
    try:
        (PROC / "self" / "comm").read_text()
        list((PROC / "self" / "fd").iterdir())
    except OSError:
        sys.exit("Codex transcript discovery cannot read /proc file descriptors")


def written(process: Path) -> Iterator[Path]:
    try:
        descriptors = list((process / "fd").iterdir())
    except (FileNotFoundError, ProcessLookupError):
        return
    for descriptor in descriptors:
        with suppress(OSError, ValueError):
            path = descriptor.readlink()
            if not (
                path.is_absolute() and path.name.startswith("rollout-") and path.suffix == ".jsonl"
            ):
                continue
            info = (process / "fdinfo" / descriptor.name).read_text().splitlines()
            flags = next((line.split()[1] for line in info if line.startswith("flags:")), "0")
            opened = descriptor.stat()
            if (
                int(flags, 8) & os.O_ACCMODE in (os.O_WRONLY, os.O_RDWR)
                and stat.S_ISREG(opened.st_mode)
                and os.path.samestat(opened, path.stat())
            ):
                yield path


def created(path: Path) -> datetime | None:
    """Codex keeps earlier rollouts open after /new and can still write to them."""
    with suppress(OSError, ValueError):
        thread = path.stem[-36:]
        if str(UUID(thread)) != thread:
            return None
        with path.open(encoding="utf-8") as file:
            first = json.loads(file.readline())
        if not isinstance(first, dict) or first.get("type") != "session_meta":
            return None
        meta = first.get("payload")
        if (
            isinstance(meta, dict)
            and meta.get("source") == "cli"
            and meta.get("originator") == "codex-tui"
            and meta.get("id") == thread
            and meta.get("session_id", thread) == thread
            and isinstance(value := meta.get("timestamp"), str)
        ):
            at = datetime.fromisoformat(value)
            return at if at.tzinfo is not None else None
    return None


def find(process: Path) -> Path | None:
    with suppress(FileNotFoundError, ProcessLookupError):
        if BINARY.fullmatch((process / "comm").read_text().strip()):
            rollouts = sorted(
                ((at, path) for path in set(written(process)) if (at := created(path)) is not None),
                reverse=True,
            )
            if rollouts and (len(rollouts) == 1 or rollouts[0][0] > rollouts[1][0]):
                return rollouts[0][1]
    return None


if __name__ == "__main__":
    if len(sys.argv) == 1:
        check_proc()
    else:
        with suppress(BrokenPipeError):
            if (path := find(PROC / str(int(sys.argv[1])))) is not None:
                sys.stdout.write(f"{path}\n")

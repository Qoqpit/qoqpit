"""Print the newest top-level TUI rollout the pane's own Codex has opened for writing."""

import json
import os
import re
import stat
import sys
import time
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


def pane_process(pane: Path) -> Path:
    """Follow the sole foreground launch beneath a PRoot tracer."""
    with suppress(OSError):
        process, traced = pane, False
        for _ in range(8):
            if process.stat().st_uid != os.geteuid():
                break
            name = (process / "comm").read_text().strip()
            if BINARY.fullmatch(name):
                return process if traced else pane
            traced |= name == "proot"
            if not traced and name not in {"sh", "bash", "dash", "zsh", "ash", "fish", "ksh"}:
                break
            children = (process / "task" / process.name / "children").read_text().split()
            if len(children) != 1:
                break
            process = pane.with_name(children[0])
    return pane


def find(process: Path) -> Path | None:
    with suppress(FileNotFoundError, ProcessLookupError):
        if BINARY.fullmatch((process / "comm").read_text().strip()):
            return newest(set(written(process)))
    return None


def newest(paths: set[Path]) -> Path | None:
    rollouts = sorted(
        ((at, path) for path in paths if (at := created(path)) is not None), reverse=True
    )
    if rollouts and (len(rollouts) == 1 or rollouts[0][0] > rollouts[1][0]):
        return rollouts[0][1]
    return None


def earlier_bytes(process: Path, info: os.stat_result) -> int:
    """The rollout prefix already there when this process began, if known."""
    with suppress(OSError, ValueError, IndexError):
        ticks = int((process / "stat").read_text().rsplit(")", 1)[1].split()[19])
        boot = time.time_ns() - time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        began = boot + ticks * 1_000_000_000 // os.sysconf("SC_CLK_TCK")
        if info.st_mtime_ns < began:
            return info.st_size
    return 0


def resume_file(process: Path, thread: str) -> Path:
    if str(UUID(thread)) != thread:
        sys.exit("Invalid Codex conversation id")
    root = codex_home(process)
    if not root.is_absolute():
        sys.exit("The Codex home could not be determined")
    paths = list((root / "sessions").glob(f"*/*/*/rollout-*-{thread}.jsonl"))
    if len(paths) != 1:
        sys.exit("The resumed Codex rollout could not be identified")
    return paths[0]


def codex_home(process: Path) -> Path:
    home, pending = b"", b""
    with (process / "environ").open("rb") as environment:
        while chunk := environment.read(4096):
            *entries, pending = (pending + chunk).split(b"\0")
            for entry in entries:
                name, _, value = entry.partition(b"=")
                if name == b"CODEX_HOME" and value:
                    return Path(os.fsdecode(value))
                if name == b"HOME":
                    home = value
    return Path(os.fsdecode(home)) / ".codex"


def input_source(process: Path, resume: str | None) -> None:
    owner = process.stat()
    if owner.st_uid != os.geteuid() or not BINARY.fullmatch((process / "comm").read_text().strip()):
        sys.exit("The terminal's Codex process was not found")
    list((process / "fd").iterdir())
    paths = set(written(process))
    if not os.path.samestat(owner, process.stat()):
        sys.exit("The terminal's Codex process changed during discovery")
    if not paths:
        if resume is None:
            sys.stdout.write("null\n")
        else:
            report_position(process, resume_file(process, resume), opened=False)
    elif (path := newest(paths)) is None:
        sys.exit("The current Codex rollout could not be determined")
    else:
        report_position(process, path, opened=True)


def report_position(process: Path, path: Path, *, opened: bool) -> None:
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or created(path) is None:
        sys.exit("The Codex rollout could not be verified")
    info = path.lstat()
    if not os.path.samestat(before, info) or (opened and path not in set(written(process))):
        sys.exit("The Codex rollout changed during discovery")
    report = [
        str(path),
        info.st_dev,
        info.st_ino,
        info.st_size,
        opened,
        earlier_bytes(process, info),
    ]
    sys.stdout.write(json.dumps(report) + "\n")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        check_proc()
    else:
        with suppress(BrokenPipeError):
            process = pane_process(PROC / str(int(sys.argv[1])))
            if sys.argv[2:3] == ["--input-source"]:
                input_source(process, next(iter(sys.argv[3:]), None))
            elif (path := find(process)) is not None:
                with suppress(FileNotFoundError):
                    sys.stdout.write(
                        json.dumps([str(path), earlier_bytes(process, path.stat())]) + "\n"
                    )

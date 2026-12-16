"""Print the newest top-level TUI rollout the pane's own Codex has opened for writing: from
/proc on Linux, and on macOS from libproc and the kernel's argument area."""

import ctypes
import itertools
import json
import os
import re
import stat
import sys
import time
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

PROC = Path("/proc")
BINARY = re.compile(r"codex(?:-(?:x86_64|aarch64)-.*)?")
DARWIN = sys.platform == "darwin"
# libproc's flavours and the sizes of the structures they fill, from <sys/proc_info.h>.
PROC_PIDLISTFDS, PROC_PIDTBSDINFO, PROC_PIDFDVNODEPATHINFO, PROC_PPID_ONLY = 1, 3, 2, 6
FD_INFO, BSD_INFO, FILE_INFO, VNODE_INFO, MAXPATHLEN = 8, 136, 24, 152, 1024
VNODE_FD_INFO = FILE_INFO + VNODE_INFO + MAXPATHLEN
PROX_FDTYPE_VNODE, FWRITE = 1, 0x2
CTL_KERN, KERN_ARGMAX, KERN_PROCARGS2 = 1, 8, 49
COUNT = 4  # bytes of the argument count that opens the argument area
SOURCES = {"cli", "vscode"}  # the terminal on its own, and against a server of its own
WRAPPER = "node"  # npm's `codex` runs the native Codex as its only child


@dataclass(frozen=True)
class DarwinProcess:
    """What `struct proc_bsdinfo` says of a process."""

    uid: int
    name: str
    started: int  # nanoseconds since the epoch


def libproc() -> ctypes.CDLL:
    return ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)


def number(data: bytes, start: int, size: int) -> int:
    return int.from_bytes(data[start : start + size], sys.byteorder)


def darwin_process(pid: int) -> DarwinProcess:
    info = ctypes.create_string_buffer(BSD_INFO)
    if (
        libproc().proc_pidinfo(pid, PROC_PIDTBSDINFO, ctypes.c_uint64(0), info, BSD_INFO)
        != BSD_INFO
    ):
        raise ProcessLookupError(pid)
    data = info.raw
    name = data[64:96].partition(b"\0")[0] or data[48:64].partition(b"\0")[0]
    seconds, micro = number(data, 120, 8), number(data, 128, 8)
    return DarwinProcess(number(data, 20, 4), os.fsdecode(name), seconds * 10**9 + micro * 1000)


def darwin_children(pid: int) -> list[int]:
    found = (ctypes.c_int * 256)()
    filled = libproc().proc_listpids(PROC_PPID_ONLY, pid, found, ctypes.sizeof(found))
    if filled < 0:
        raise OSError(ctypes.get_errno(), "proc_listpids")
    return [found[at] for at in range(filled // ctypes.sizeof(ctypes.c_int)) if found[at] > 0]


def darwin_descriptors(pid: int) -> list[int]:
    """The process's descriptors of files, devices and folders."""
    listed = ctypes.create_string_buffer(FD_INFO * 4096)
    filled = libproc().proc_pidinfo(pid, PROC_PIDLISTFDS, ctypes.c_uint64(0), listed, len(listed))
    if filled <= 0:
        raise ProcessLookupError(pid)
    data = listed.raw[:filled]
    return [
        int.from_bytes(data[at : at + 4], sys.byteorder, signed=True)
        for at in range(0, len(data) - FD_INFO + 1, FD_INFO)
        if number(data, at + 4, 4) == PROX_FDTYPE_VNODE
    ]


def darwin_written(pid: int) -> Iterator[Path]:
    """The regular files the process holds open for writing that are still at their paths."""
    lib = libproc()
    for descriptor in darwin_descriptors(pid):
        info = ctypes.create_string_buffer(VNODE_FD_INFO)
        filled = lib.proc_pidfdinfo(pid, descriptor, PROC_PIDFDVNODEPATHINFO, info, VNODE_FD_INFO)
        if filled != VNODE_FD_INFO:
            continue
        data = info.raw
        name = data[FILE_INFO + VNODE_INFO : VNODE_FD_INFO].partition(b"\0")[0]
        path = Path(os.fsdecode(name))
        if not (
            path.is_absolute() and path.name.startswith("rollout-") and path.suffix == ".jsonl"
        ):
            continue
        # `struct vinfo_stat` opens `struct vnode_info`: its device, mode and inode.
        device, mode = number(data, FILE_INFO, 4), number(data, FILE_INFO + 4, 2)
        inode = number(data, FILE_INFO + 8, 8)
        with suppress(OSError):
            now = path.stat()
            if (
                number(data, 0, 4) & FWRITE
                and stat.S_ISREG(mode)
                and (now.st_dev, now.st_ino) == (device, inode)
            ):
                yield path


def darwin_environment(pid: int) -> list[bytes]:
    libc = ctypes.CDLL(None, use_errno=True)
    largest = ctypes.c_int()
    sysctl(libc, [CTL_KERN, KERN_ARGMAX], ctypes.byref(largest), ctypes.sizeof(largest))
    area = ctypes.create_string_buffer(largest.value)
    length = sysctl(libc, [CTL_KERN, KERN_PROCARGS2, pid], area, largest.value)
    return environment_fields(area.raw[:length])


def sysctl(libc: ctypes.CDLL, name: list[int], into: object, size: int) -> int:
    mib = (ctypes.c_int * len(name))(*name)
    length = ctypes.c_size_t(size)
    if libc.sysctl(mib, len(name), into, ctypes.byref(length), None, 0) != 0:
        raise OSError(ctypes.get_errno(), "sysctl")
    return length.value


def environment_fields(area: bytes) -> list[bytes]:
    """The environment in macOS's argument area: the number of arguments, the executable's path,
    the zeros after it, the arguments, then the environment up to an empty field."""
    if len(area) < COUNT:
        raise ValueError("Unknown argument area")
    count = int.from_bytes(area[:COUNT], sys.byteorder)
    start = area.index(b"\0", COUNT)
    while start < len(area) and area[start] == 0:
        start += 1
    fields = area[start:].split(b"\0")
    if count < 1 or len(fields) <= count:
        raise ValueError("Unknown argument area")
    return list(itertools.takewhile(bool, fields[count:]))


def darwin_pane_process(pane: Path) -> Path:
    """The pane's own Codex, or the native Codex that npm's `codex` wrapper runs as its only
    child."""
    with suppress(OSError):
        pid = int(pane.name)
        if darwin_process(pid).name == WRAPPER:
            match darwin_children(pid):
                case [child] if darwin_process(child).uid == os.geteuid() and BINARY.fullmatch(
                    darwin_process(child).name
                ):
                    return pane.with_name(str(child))
    return pane


def process_name(process: Path) -> str:
    if DARWIN:
        return darwin_process(int(process.name)).name
    return (process / "comm").read_text().strip()


def check_proc() -> None:
    if DARWIN:
        try:
            darwin_descriptors(os.getpid())
            darwin_environment(os.getpid())
        except (OSError, ValueError):
            sys.exit("Codex transcript discovery cannot read this Mac's processes")
        return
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
    if DARWIN:
        with suppress(ProcessLookupError):
            yield from darwin_written(int(process.name))
        return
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
            and meta.get("source") in SOURCES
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
    if DARWIN:
        return darwin_pane_process(pane)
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
        if BINARY.fullmatch(process_name(process)):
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
    if DARWIN:
        with suppress(OSError):
            if info.st_mtime_ns < darwin_process(int(process.name)).started:
                return info.st_size
        return 0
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
    if DARWIN:
        found = dict(field.partition(b"=")[::2] for field in darwin_environment(int(process.name)))
        if found.get(b"CODEX_HOME"):
            return Path(os.fsdecode(found[b"CODEX_HOME"]))
        return Path(os.fsdecode(found.get(b"HOME", b""))) / ".codex"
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


def owner(process: Path) -> tuple[int, int, int]:
    """Who owns the process, and what tells it from a later one with its number."""
    if DARWIN:
        found = darwin_process(int(process.name))
        return found.uid, found.started, 0
    info = process.stat()
    return info.st_uid, info.st_dev, info.st_ino


def input_source(process: Path, resume: str | None) -> None:
    before = owner(process)
    if before[0] != os.geteuid() or not BINARY.fullmatch(process_name(process)):
        sys.exit("The terminal's Codex process was not found")
    if DARWIN:
        darwin_descriptors(int(process.name))
    else:
        list((process / "fd").iterdir())
    paths = set(written(process))
    if before != owner(process):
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

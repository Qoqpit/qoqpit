"""The disk and the memory of the computer the kernel runs on, read as plain numbers for
the sidebar's indicators (indicators.py). In a container with a memory limit (cgroup v2)
the memory is the container's; elsewhere Linux's /proc/meminfo, or a Mac's vm_stat."""

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

CGROUP = Path("/sys/fs/cgroup")
MEMINFO = Path("/proc/meminfo")


@dataclass(frozen=True)
class DiskReading:
    total: int
    used: int
    free: int


@dataclass(frozen=True)
class MemoryReading:
    total: int
    available: int
    limited: bool = False
    """Whether `total` is a container's limit rather than the computer's memory."""


def read_disk(folder: Path) -> DiskReading | None:
    """The disk that holds `folder`, or its nearest folder that exists."""
    for path in (folder, *folder.parents):
        if path.exists():
            try:
                usage = shutil.disk_usage(path)
            except OSError:
                return None
            return DiskReading(total=usage.total, used=usage.used, free=usage.free)
    return None


def cgroup_memory(root: Path = CGROUP) -> MemoryReading | None:
    """The memory of a container with a limit: the limit, and what is left of it once the
    memory in use, less the file cache it can give back, is taken."""
    try:
        limit = (root / "memory.max").read_text().strip()
        current = int((root / "memory.current").read_text())
        stat = (root / "memory.stat").read_text()
    except (OSError, ValueError):
        return None
    if not limit.isdigit():
        return None
    found = re.search(r"^inactive_file (\d+)$", stat, re.MULTILINE)
    used = max(0, current - (int(found.group(1)) if found else 0))
    return MemoryReading(total=int(limit), available=max(0, int(limit) - used), limited=True)


def meminfo_memory(text: str) -> MemoryReading | None:
    """The memory /proc/meminfo states: MemTotal and MemAvailable, in kB."""
    values = dict(re.findall(r"^(\w+):\s+(\d+) kB$", text, re.MULTILINE))
    if "MemTotal" not in values or "MemAvailable" not in values:
        return None
    return MemoryReading(
        total=int(values["MemTotal"]) * 1024, available=int(values["MemAvailable"]) * 1024
    )


def vm_stat_memory(total: int, text: str) -> MemoryReading | None:
    """A Mac's memory: its size, and the free, inactive and speculative pages of vm_stat."""
    page = re.search(r"page size of (\d+) bytes", text)
    counts = dict(re.findall(r"^Pages (free|inactive|speculative):\s+(\d+)\.$", text, re.MULTILINE))
    if page is None or not counts:
        return None
    return MemoryReading(total=total, available=sum(map(int, counts.values())) * int(page.group(1)))


def mac_output(*command: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed commands of the Mac, no input of anyone
        command, capture_output=True, text=True, timeout=2, check=True
    ).stdout


def read_memory() -> MemoryReading | None:
    if (limited := cgroup_memory()) is not None:
        return limited
    try:
        if MEMINFO.exists():
            return meminfo_memory(MEMINFO.read_text())
        if sys.platform == "darwin":
            return vm_stat_memory(
                int(mac_output("/usr/sbin/sysctl", "-n", "hw.memsize")),
                mac_output("/usr/bin/vm_stat"),
            )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None

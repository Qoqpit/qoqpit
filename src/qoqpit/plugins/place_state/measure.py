"""Run in a place by `python3 -I -c`, with the standard library only: print as JSON the
disk of the folder sessions start in there, the memory and the processor, as plain numbers.

The folder is the one the New session form starts in: the folder the place runs commands
in, or the shared workspaces' when that is the home or the root. The disk is what is left
to the account (`free`, as df counts it, without what is kept for the system). In a
container with a memory limit (cgroup v2) the memory is the container's; elsewhere
Linux's /proc/meminfo, or a Mac's vm_stat. The processor is the share of its time busy over
a moment (Linux's /proc/stat read twice, a Mac's `top` sampled twice), or, where that cannot
be read, the load of the last minute over its cores.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

CGROUP = Path("/sys/fs/cgroup")
MEMINFO = Path("/proc/meminfo")
STAT = Path("/proc/stat")
SAMPLE = 0.5
"""Seconds between the two readings of the processor's time."""
SHARED = Path("/workspaces")


def workspace() -> Path:
    home, root, here = Path.home(), Path("/"), Path.cwd()
    first = SHARED if here in (home, root) else here
    for folder in (first, home, root):
        if folder.is_dir() and os.access(folder, os.R_OK | os.X_OK):
            return folder
    return root


def disk(folder: Path) -> dict[str, int]:
    usage = shutil.disk_usage(folder)
    return {"total": usage.total, "used": usage.used, "free": usage.free}


def cgroup_memory() -> dict[str, int | bool] | None:
    """A container's limit, and what is left of it once the memory in use, less the file
    cache it can give back, is taken."""
    try:
        limit = (CGROUP / "memory.max").read_text().strip()
        current = int((CGROUP / "memory.current").read_text())
        stat = (CGROUP / "memory.stat").read_text()
    except (OSError, ValueError):
        return None
    if not limit.isdigit():
        return None
    found = re.search(r"^inactive_file (\d+)$", stat, re.MULTILINE)
    used = max(0, current - (int(found.group(1)) if found else 0))
    return {"total": int(limit), "available": max(0, int(limit) - used), "limited": True}


def meminfo_memory() -> dict[str, int | bool] | None:
    values = dict(re.findall(r"^(\w+):\s+(\d+) kB$", MEMINFO.read_text(), re.MULTILINE))
    if "MemTotal" not in values or "MemAvailable" not in values:
        return None
    total, available = int(values["MemTotal"]) * 1024, int(values["MemAvailable"]) * 1024
    return {"total": total, "available": available, "limited": False}


def mac_output(*command: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed commands of the Mac, no input of anyone
        command, capture_output=True, text=True, timeout=2, check=True
    ).stdout


def mac_memory() -> dict[str, int | bool] | None:
    """A Mac's memory: its size, and the free, inactive and speculative pages of vm_stat."""
    text = mac_output("/usr/bin/vm_stat")
    page = re.search(r"page size of (\d+) bytes", text)
    counts = re.findall(r"^Pages (?:free|inactive|speculative):\s+(\d+)\.$", text, re.MULTILINE)
    if page is None or not counts:
        return None
    total = int(mac_output("/usr/sbin/sysctl", "-n", "hw.memsize"))
    available = sum(map(int, counts)) * int(page.group(1))
    return {"total": total, "available": available, "limited": False}


def memory() -> dict[str, int | bool] | None:
    if (limited := cgroup_memory()) is not None:
        return limited
    try:
        if MEMINFO.exists():
            return meminfo_memory()
        if sys.platform == "darwin":
            return mac_memory()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def stat_times() -> tuple[int, int]:
    """The idle and the whole time of all processors, in ticks, from /proc/stat."""
    fields = [int(each) for each in STAT.read_text().splitlines()[0].split()[1:9]]
    return fields[3] + fields[4], sum(fields)


def linux_busy() -> float | None:
    first_idle, first_all = stat_times()
    time.sleep(SAMPLE)
    idle, whole = stat_times()
    return None if whole <= first_all else 1 - (idle - first_idle) / (whole - first_all)


def mac_busy() -> float | None:
    """The idle share of the second sample of `top`, the first being the average since boot."""
    text = mac_output("/usr/bin/top", "-l", "2", "-n", "0", "-s", "1")
    found = re.findall(r"CPU usage:.*?([\d.]+)% idle", text)
    return 1 - float(found[-1]) / 100 if len(found) == 2 else None  # noqa: PLR2004 - two samples


def cpu() -> dict[str, float | int | None] | None:
    cores = os.cpu_count() or 1
    try:
        load = os.getloadavg()[0]
    except OSError:
        load = None
    busy = None
    try:
        if STAT.exists():
            busy = linux_busy()
        elif sys.platform == "darwin":
            busy = mac_busy()
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        busy = None
    if busy is None and load is not None:
        busy = load / cores
    if busy is None:
        return None
    return {"busy": min(1.0, max(0.0, busy)), "cores": cores, "load": load}


folder = workspace()
json.dump(
    {"folder": str(folder), "disk": disk(folder), "memory": memory(), "cpu": cpu()}, sys.stdout
)

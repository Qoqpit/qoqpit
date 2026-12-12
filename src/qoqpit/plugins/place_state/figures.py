"""A place's disk, memory and processor as the sidebar and the warning sign show them, worked
out from plain numbers so that they are tested without a machine: the share in use, the warnings
near the limits of the plugin's settings, and, from the disk's recent growth, in about how
long it fills.

The pace is the straight line through the hourly readings of the last three days, which
evens out day and night and still follows a change within a day or two; a rise of more
than a gigabyte between two readings is something deleted, taken out so that a cleanup
moves the line without flattening it. Under twelve readings, or a day of them, it says
nothing, nor when the disk is not filling or lasts longer than the readings kept.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from pydantic import ValidationError

from qoqpit.plugin_api import ApiModel, Indicator, Problem

LOCAL = "local"
"""The place of the kernel's own computer."""
PAGE = "place-state"
"""The plugin's Settings page, where the warnings lead."""
DISK_SPARE = 2 * 10**9
"""The free bytes of a disk below which it warns, however large the disk."""
HOUR, DAY = 3600, 86400
KEPT = 30 * DAY
"""How long the hourly readings of a disk are kept."""
TREND = 3 * DAY
LEAST = DAY
FEWEST = 12
FREED = 10**9
FILLS_SOON = 3 * DAY
"""A disk that fills sooner than this at its recent pace warns."""
State = Literal["measured", "asleep", "unreachable", "unused", "failed"]
History = list[tuple[float, int]]
"""Hourly readings of a disk: when, as seconds since the epoch, and the bytes free."""


class Disk(ApiModel):
    total: int
    used: int
    free: int
    """What is left to the account, without what is kept for the system."""


class Memory(ApiModel):
    total: int
    available: int
    limited: bool = False
    """Whether `total` is a container's limit rather than the computer's memory."""


class Cpu(ApiModel):
    busy: float
    """The share of the processors' time in use over a moment, 0 to 1."""
    cores: int
    load: float | None = None
    """The load of the last minute, when the place says it."""


class Measured(ApiModel):
    """What measure.py prints."""

    folder: str
    disk: Disk
    memory: Memory | None
    cpu: Cpu | None = None


class PlaceFigures(ApiModel):
    id: str
    name: str
    state: State
    """Measured at the last round; or asleep (its machine does not run), unreachable,
    unused (a remote place nothing runs in), or failed, each not measured then."""
    reason: str | None = None
    """Why it was not measured at the last round, in words."""
    at: datetime | None = None
    """When the figures were read; they stay from an earlier round when it was not."""
    folder: str | None = None
    """The folder whose disk was read: the one sessions start in there."""
    disk: Disk | None = None
    full_in: float | None = None
    """Seconds until the disk is full at its recent pace; None when that cannot be told."""
    memory: Memory | None = None
    cpu: Cpu | None = None


class ShownFigures(PlaceFigures):
    """A place's figures with what the page says of them."""

    disk_warning: str | None = None
    """The disk near its limit, in words, such as "Nearly full, 2 GB free"."""
    disk_detail: str | None = None
    memory_warning: str | None = None
    memory_detail: str | None = None
    cpu_detail: str | None = None


class PlaceFiguresList(ApiModel):
    places: list[ShownFigures]


class Limits(ApiModel):
    disk: float
    """The share of a disk in use from which it warns."""
    memory: float


def measured(output: str) -> Measured | None:
    try:
        return Measured.model_validate_json(output)
    except ValidationError:
        return None


def size(count: float) -> str:
    """A number of bytes as people read it: "35.4 GB", "820 MB"."""
    for unit, scale in (("TB", 10**12), ("GB", 10**9), ("MB", 10**6)):
        if count >= scale:
            return (
                f"{count / scale:.1f} {unit}"
                if count < 100 * scale
                else f"{count / scale:.0f} {unit}"
            )
    return f"{count / 1000:.0f} kB"


def percent(share: float) -> str:
    return f"{min(100, max(0, round(share * 100)))}%"


def about(seconds: float) -> str:
    """A time ahead as people say it: in hours below a day and a half, else in days."""
    if seconds < HOUR:
        return "less than an hour"
    if seconds < HOUR * 3 / 2:
        return "about an hour"
    if seconds < DAY * 3 / 2:
        return f"about {round(seconds / HOUR)} hours"
    return f"about {round(seconds / DAY)} days"


def disk_share(disk: Disk) -> float:
    whole = disk.used + disk.free
    return disk.used / whole if whole else 1.0


def memory_share(memory: Memory) -> float:
    return max(0, memory.total - memory.available) / memory.total if memory.total else 0.0


def full_in(history: History) -> float | None:
    """Seconds from the newest reading until the disk is full at the pace of the readings
    of the last three days; 0 when it already is; None when it cannot be told."""
    if not history:
        return None
    last_at, last_free = history[-1]
    if last_free <= 0:
        return 0
    recent = [(at, free) for at, free in history if at >= last_at - TREND]
    if len(recent) < FEWEST or last_at - recent[0][0] < LEAST:
        return None
    points, freed = [], 0
    for index, (at, free) in enumerate(recent):
        if index and free - recent[index - 1][1] > FREED:
            freed += free - recent[index - 1][1]
        points.append((at, free - freed))
    mean_at = sum(at for at, _ in points) / len(points)
    mean_free = sum(free for _, free in points) / len(points)
    slope = sum((at - mean_at) * (free - mean_free) for at, free in points) / sum(
        (at - mean_at) ** 2 for at, _ in points
    )
    if slope >= 0 or last_free / -slope > KEPT:
        return None
    return last_free / -slope


def kept(history: History, at: float, free: int) -> History:
    """The hourly readings with this one added, when the newest is an hour old, and those
    older than the readings kept left out."""
    if history and at - history[-1][0] < HOUR:
        return history
    return [(when, left) for when, left in history if when > at - KEPT] + [(at, free)]


def disk_warning(figures: PlaceFigures, limits: Limits) -> str | None:
    disk = figures.disk
    if disk is None:
        return None
    if disk_share(disk) >= limits.disk or disk.free < DISK_SPARE:
        return f"Nearly full, {size(disk.free)} free"
    if figures.full_in is not None and figures.full_in < FILLS_SOON:
        return f"Full in {about(figures.full_in)}"
    return None


def memory_warning(figures: PlaceFigures, limits: Limits) -> str | None:
    memory = figures.memory
    if memory is None or memory_share(memory) < limits.memory:
        return None
    return f"Nearly all in use, {size(memory.available)} left"


def whose(figures: PlaceFigures) -> str:
    return "this computer" if figures.id == LOCAL else figures.name


def disk_detail(figures: PlaceFigures, disk: Disk) -> str:
    detail = (
        f"The disk of {whose(figures)} where sessions start ({figures.folder}): "
        f"{size(disk.used)} used of {size(disk.used + disk.free)}, {size(disk.free)} free."
    )
    if figures.full_in is not None:
        detail += f" Full in {about(figures.full_in)} at the pace of the last 3 days."
    return detail


def memory_detail(figures: PlaceFigures, memory: Memory) -> str:
    container = ", a container with a limit" if memory.limited else ""
    used = max(0, memory.total - memory.available)
    return (
        f"The memory of {whose(figures)}{container}: {size(used)} in use of "
        f"{size(memory.total)}, {size(memory.available)} available."
    )


def cpu_detail(figures: PlaceFigures, cpu: Cpu) -> str:
    cores = f"{cpu.cores} core" + ("" if cpu.cores == 1 else "s")
    load = "" if cpu.load is None else f", load {cpu.load:.1f} over the last minute"
    busy = percent(cpu.busy)
    return f"The processor of {whose(figures)}: {busy} busy over a moment on {cores}{load}."


def unavailable(id: str, label: str, figures: PlaceFigures) -> Indicator:
    return Indicator(
        id=id,
        label=label,
        value="unavailable",
        detail=f"This computer could not be measured: {figures.reason}.",
    )


def disk_indicator(figures: PlaceFigures | None, limits: Limits) -> Indicator | None:
    """The sidebar's Disk for the kernel's computer: the share in use, its warning, and in
    its tooltip the figures and when it fills, as far as that can be told."""
    id, label = "place-state.disk", "Disk"
    if figures is None or figures.state not in ("measured", "failed", "unreachable"):
        return None
    if figures.state != "measured" or figures.disk is None:
        return unavailable(id, label, figures)
    meaning = disk_warning(figures, limits)
    share = disk_share(figures.disk)
    return Indicator(
        id=id,
        label=label,
        value=percent(share),
        share=share,
        level="normal" if meaning is None else "warning",
        meaning=meaning,
        detail=disk_detail(figures, figures.disk),
    )


def memory_indicator(figures: PlaceFigures | None, limits: Limits) -> Indicator | None:
    id, label = "place-state.memory", "Memory"
    if figures is None or figures.state not in ("measured", "failed", "unreachable"):
        return None
    if figures.state != "measured" or figures.memory is None:
        return unavailable(id, label, figures) if figures.state != "measured" else None
    meaning = memory_warning(figures, limits)
    share = memory_share(figures.memory)
    return Indicator(
        id=id,
        label=label,
        value=percent(share),
        share=share,
        level="normal" if meaning is None else "warning",
        meaning=meaning,
        detail=memory_detail(figures, figures.memory),
    )


def cpu_indicator(figures: PlaceFigures | None, _limits: Limits) -> Indicator | None:
    """The sidebar's CPU for the kernel's computer: the share of its time busy. It has no
    limit to warn at: a busy processor is work being done."""
    id, label = "place-state.cpu", "CPU"
    if figures is None or figures.state not in ("measured", "failed", "unreachable"):
        return None
    if figures.state != "measured" or figures.cpu is None:
        return unavailable(id, label, figures) if figures.state != "measured" else None
    return Indicator(
        id=id,
        label=label,
        value=percent(figures.cpu.busy),
        share=figures.cpu.busy,
        level="normal",
        detail=cpu_detail(figures, figures.cpu),
    )


def place_problems(places: Sequence[PlaceFigures], limits: Limits) -> list[Problem]:
    """The warnings by Settings, naming the place: a disk or a memory near its limit, of
    the places measured at the last round."""
    found = []
    for figures in places:
        if figures.state != "measured":
            continue
        if figures.disk is not None and (meaning := disk_warning(figures, limits)):
            found.append(warning(figures, "disk", meaning, disk_detail(figures, figures.disk)))
        if figures.memory is not None and (meaning := memory_warning(figures, limits)):
            found.append(
                warning(figures, "memory", meaning, memory_detail(figures, figures.memory))
            )
    return found


def warning(figures: PlaceFigures, part: str, meaning: str, detail: str) -> Problem:
    """A warning that names the place, such as "Lab: disk nearly full, 1.5 GB free"."""
    return Problem(
        source="place",
        id=f"{figures.id}.{part}",
        title=f"{figures.name}: {part} {meaning[:1].lower()}{meaning[1:]}",
        reason=detail,
        page=PAGE,
    )


def shown(figures: PlaceFigures, limits: Limits) -> ShownFigures:
    """The figures with their warnings near the limits and their details in words."""
    disk, memory, cpu = figures.disk, figures.memory, figures.cpu
    return ShownFigures(
        **figures.model_dump(),
        disk_warning=disk_warning(figures, limits),
        disk_detail=None if disk is None else disk_detail(figures, disk),
        memory_warning=memory_warning(figures, limits),
        memory_detail=None if memory is None else memory_detail(figures, memory),
        cpu_detail=None if cpu is None else cpu_detail(figures, cpu),
    )

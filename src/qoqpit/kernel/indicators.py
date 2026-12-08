"""The small indicators the page shows above Settings: the disk and the memory of the
computer the kernel runs on and what the sessions have cost, and any a plugin adds.

An indicator comes from an `IndicatorSource` contributed to `INDICATORS`, the kernel's own
like a plugin's; `kernel.indicators.list` reads each one in turn. A source gives None while
its indicator is hidden or has nothing to show. The figures and their warnings are worked
out here from plain numbers, so that they can be tested without the machine's own; the
readings of this machine are in machine_figures.py.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

import anyio.to_thread

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.kinds import Kind
from qoqpit.kernel.machine_figures import DiskReading, MemoryReading, read_disk, read_memory
from qoqpit.kernel.settings import Setting, Settings
from qoqpit.kernel.usage import Spent, UsageBook

Level = Literal["normal", "warning"]
NEARLY_FULL = 0.9
"""The share of the disk or the memory in use from which its indicator warns."""
DISK_SPARE = 2 * 10**9
"""The free bytes of the disk below which its indicator warns, however large the disk."""
CENTS_BELOW = 1000
"""The cost from which the spending is shown in whole dollars."""
PERIODS = ("day", "week", "month", "all")


class Indicator(ApiModel):
    """One indicator as the page draws it: a label, a short figure, an optional bar, the
    figures in words for its tooltip, and a warning with its meaning."""

    id: str
    label: str
    value: str
    """The short figure shown beside the label, such as "62%" or "$4.20"."""
    detail: str
    """The figures in full, for its tooltip."""
    share: float | None = None
    """How full its bar is, from 0 to 1; None for an indicator without a bar."""
    level: Level = "normal"
    meaning: str | None = None
    """What a warning means, in words; None while the level is normal."""


class IndicatorList(ApiModel):
    indicators: list[Indicator]


@runtime_checkable
class IndicatorSource(Protocol):
    """Gives one indicator. `id` is unique among the sources; `indicator` is read about
    every ten seconds while a page shows the sidebar, and gives None while hidden."""

    @property
    def id(self) -> str: ...

    async def indicator(self) -> Indicator | None: ...


INDICATORS: Kind[IndicatorSource] = Kind("indicators", IndicatorSource, lambda source: source.id)

SHOW_DISK = Setting(
    name="sidebarDisk",
    value_type=bool,
    default=True,
    label="Disk in the sidebar",
    description="Show above Settings how full the disk of the kernel's computer is.",
    order=4,
)
SHOW_MEMORY = Setting(
    name="sidebarMemory",
    value_type=bool,
    default=True,
    label="Memory in the sidebar",
    description="Show above Settings how much of the kernel computer's memory is in use.",
    order=4,
)
SHOW_SPENDING = Setting(
    name="sidebarSpending",
    value_type=bool,
    default=True,
    label="Spending in the sidebar",
    description="Show above Settings what the sessions have cost, at list prices.",
    order=4,
)
SPENDING_PERIOD = Setting(
    name="spendingPeriod",
    value_type=str,
    default="day",
    label="Spending period",
    description="The time the spending in the sidebar covers.",
    choices=PERIODS,
    choice_labels=("Today", "The last 7 days", "The last 30 days", "Since the first session"),
    order=4,
)
LABELS = {"day": "Today", "week": "7 days", "month": "30 days", "all": "In all"}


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


def disk_indicator(reading: DiskReading) -> Indicator:
    """The disk's indicator: the share in use, warning when nearly full or nearly out of
    room."""
    share = reading.used / reading.total if reading.total else 0.0
    warn = share >= NEARLY_FULL or reading.free < DISK_SPARE
    return Indicator(
        id="kernel.disk",
        label="Disk",
        value=percent(share),
        share=share,
        level="warning" if warn else "normal",
        meaning=f"Nearly full, {size(reading.free)} free" if warn else None,
        detail=(
            f"The disk of the kernel's computer, where its data is kept: {size(reading.used)} "
            f"used of {size(reading.total)}, {size(reading.free)} free."
        ),
    )


def memory_indicator(reading: MemoryReading) -> Indicator:
    """The memory's indicator: the share in use, warning when nearly all of it is."""
    used = max(0, reading.total - reading.available)
    share = used / reading.total if reading.total else 0.0
    warn = share >= NEARLY_FULL
    whose = "container" if reading.limited else "computer"
    return Indicator(
        id="kernel.memory",
        label="Memory",
        value=percent(share),
        share=share,
        level="warning" if warn else "normal",
        meaning=f"Nearly all in use, {size(reading.available)} left" if warn else None,
        detail=(
            f"The memory of the kernel's {whose}: {size(used)} in use of {size(reading.total)}, "
            f"{size(reading.available)} available."
        ),
    )


def period_start(period: str, at: datetime) -> datetime | None:
    """When the spending of `period` begins, seen at `at` in its own time zone; None for
    every reply ever kept."""
    if period == "day":
        return at.replace(hour=0, minute=0, second=0, microsecond=0)
    if period in ("week", "month"):
        return at - timedelta(days=7 if period == "week" else 30)
    return None


def money(cost: float) -> str:
    return f"${cost:,.2f}" if cost < CENTS_BELOW else f"${cost:,.0f}"


def spending_indicator(spent: Spent, period: str) -> Indicator:
    """The spending's indicator: the estimated cost of the period, with its tokens and
    the models it leaves out for want of a price."""
    words = {"day": "today", "week": "in the last 7 days", "month": "in the last 30 days"}
    when = words.get(period, "since the first session kept")
    sessions = "1 session" if spent.sessions == 1 else f"{spent.sessions} sessions"
    detail = (
        f"What the sessions cost {when}, an estimate at list prices from the tokens the kernel "
        f"counts: {money(spent.cost)} for {spent.tokens:,} tokens in {sessions}."
    )
    if spent.unpriced:
        detail += f" Left out for want of a price: {', '.join(spent.unpriced)}."
    return Indicator(
        id="kernel.spending",
        label=f"Spent · {LABELS.get(period, LABELS['all'])}",
        value=money(spent.cost),
        detail=detail,
    )


class Disk:
    id = "kernel.disk"

    def __init__(self, settings: Settings, folder: Callable[[], Path]) -> None:
        self.shown = settings.declare("kernel", SHOW_DISK)
        self.settings, self.folder = settings, folder

    async def indicator(self) -> Indicator | None:
        if not self.settings.value(self.shown):
            return None
        reading = await anyio.to_thread.run_sync(read_disk, self.folder())
        return None if reading is None else disk_indicator(reading)


class Memory:
    id = "kernel.memory"

    def __init__(self, settings: Settings) -> None:
        self.shown = settings.declare("kernel", SHOW_MEMORY)
        self.settings = settings

    async def indicator(self) -> Indicator | None:
        if not self.settings.value(self.shown):
            return None
        reading = await anyio.to_thread.run_sync(read_memory)
        return None if reading is None else memory_indicator(reading)


class Spending:
    id = "kernel.spending"

    def __init__(self, settings: Settings, book: UsageBook) -> None:
        self.shown = settings.declare("kernel", SHOW_SPENDING)
        self.period = settings.declare("kernel", SPENDING_PERIOD)
        self.settings, self.book = settings, book

    async def indicator(self) -> Indicator | None:
        if not self.settings.value(self.shown):
            return None
        period = self.settings.value(self.period)
        since = period_start(period, datetime.now().astimezone())
        return spending_indicator(self.book.spent(since), period)

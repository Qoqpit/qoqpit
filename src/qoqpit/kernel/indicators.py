"""The small indicators the page shows above Settings: those the plugins add, such as the
disk and the memory of a place, and what the sessions have cost, the kernel's own.

An indicator comes from an `IndicatorSource` contributed to `INDICATORS`, the kernel's own
like a plugin's; `kernel.indicators.list` reads each one in turn. A source gives None while
its indicator is hidden or has nothing to show. The spending's figures are worked out here
from plain numbers, so that they can be tested without the sessions' own.
"""

from datetime import datetime, timedelta
from typing import Literal, Protocol, runtime_checkable

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.kinds import Kind
from qoqpit.kernel.settings import Setting, Settings
from qoqpit.kernel.usage import Spent, UsageBook

Level = Literal["normal", "warning"]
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

SHOW_SPENDING = Setting(
    name="sidebarSpending",
    value_type=bool,
    default=True,
    label="Spending in the sidebar",
    description="Show above Settings what the sessions have cost, at list prices.",
    order=4,
    section="Spending",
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
    section="Spending",
)
LABELS = {"day": "Today", "week": "7 days", "month": "30 days", "all": "In all"}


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

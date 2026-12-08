"""What is kept of a session's wake, how the API shows it, and when it is due.

A session's agent sets its own wake, minutes of each hour and a text, with its message key.
The wake belongs to the conversation the session had when it was set, and is kept in the
session's record (`SessionRecord.wake`), so that it outlasts a restart of the kernel.
"""

from datetime import datetime, timedelta
from typing import Annotated

from pydantic import Field, StringConstraints

from qoqpit.kernel.api.table import ApiModel

MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
PREFIX = "wake-"
"""The start of a wake's event in the conversation while it waits for the agent."""
Minute = Annotated[int, Field(ge=0, le=59)]
WakeText = Annotated[
    str, StringConstraints(min_length=1, max_length=8000, pattern=r"^[^\x00]*[^\x00\s][^\x00]*$")
]
"""A wake's text: at most 8000 characters, not only spaces, without a NUL."""


class WakeInfo(ApiModel):
    minutes: list[int]
    """The minutes of each hour it is due at, in order, on the kernel's computer's clock."""
    text: str
    """What the agent is given, after a line saying that it is its own wake."""
    since: datetime
    """When the session's agent set it."""
    last: datetime | None = None
    """The minute it was last given to the agent; None before the first time."""


class Wake(WakeInfo):
    """What is kept of a session's wake."""

    conversation: str
    """The conversation it belongs to; another conversation in the session has none."""

    def info(self) -> WakeInfo:
        return WakeInfo.model_validate(self.model_dump(exclude={"conversation"}))


class WakeSet(ApiModel):
    key: str
    """The message key of the session whose agent sets its own wake."""
    minutes: list[Minute] = Field(min_length=1, max_length=12)
    """Up to twelve minutes of each hour, 0 to 59."""
    text: WakeText


class WakeOwner(ApiModel):
    """Whose wake: the session the message key names, for its agent, or the session, for
    the person; exactly one of them."""

    key: str | None = None
    session: str | None = None


class WakeShown(ApiModel):
    session: str
    wake: WakeInfo | None
    """None while the session has no wake in its current conversation."""


def shown(wake: Wake | None, conversation: str | None, *, ended: bool) -> WakeInfo | None:
    """The wake a session shows: none once it ended or its conversation is another."""
    if wake is None or ended or wake.conversation != conversation:
        return None
    return wake.info()


def due(wake: Wake, at: datetime) -> datetime | None:
    """The wake's minute that is due at `at`, while that minute lasts, unless the wake was
    set after it began or was already given at it."""
    hour = at.replace(minute=0, second=0, microsecond=0)
    starts = [start + m * MINUTE for start in (hour - HOUR, hour) for m in wake.minutes]
    minute = max(start for start in starts if start <= at)
    given = wake.since if wake.last is None else max(wake.since, wake.last)
    return minute if minute > given and at < minute + MINUTE else None


def next_minute(at: datetime) -> float:
    """Seconds from `at` to the start of the next minute."""
    return (at.replace(second=0, microsecond=0) + MINUTE - at).total_seconds()

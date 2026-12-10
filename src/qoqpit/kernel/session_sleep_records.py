"""Sleep records for sessions: `Sleep` and `asleep`, moved from `session_records`."""

from datetime import datetime
from typing import TYPE_CHECKING, Literal

from qoqpit.kernel.api.table import ApiModel

if TYPE_CHECKING:
    from qoqpit.kernel.session_records import SessionRecord


class Sleep(ApiModel):
    """A session's sleep: asked for and pending until its agent's current work has ended,
    then sleeping, its agent ended and its conversation kept for a wake, which starts the
    agent again in it."""

    state: Literal["pending", "sleeping"]
    by: Literal["person", "idle"]
    """Who put it to sleep: the person, or the kernel once the session sat idle."""
    asked: datetime
    since: datetime | None = None
    """When it fell asleep; None while pending."""
    idle: int | None = None
    """The minutes the session had been idle when the kernel put it to sleep."""


def asleep(record: "SessionRecord") -> bool:
    """Whether the session sleeps: its agent ended for a sleep and has not been woken."""
    return record.sleep is not None and record.sleep.state == "sleeping"

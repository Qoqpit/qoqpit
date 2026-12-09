"""What an agent does beside its answers to the person, as its harness's own record says: a
compaction of its conversation, whoever started it, and the commands and subagents it left
running in the background, which outlive its answer.

A harness that reads them offers `SideWorkSession`. The kernel (`side_work.py`) reads it about
once a second while the agent runs, shows it in the session's info (`work`) and writes the
end of each compaction into the chat. A harness that cannot tell offers nothing, or leaves out
what it cannot tell; the page then shows nothing of it, never a guess.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel

Trigger = Literal["auto", "manual"]
"""How a compaction began: by itself, as the conversation filled up, or on request, by a
command typed in the agent's terminal or given from the page."""
BackgroundKind = Literal["command", "subagent"]
LABEL = 300
"""The characters of a background task's label the info keeps."""
SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class Compaction:
    """One compaction of the conversation, under way while `ended` is None."""

    id: str
    """The same on every reading, also when the session is opened again."""
    trigger: Trigger | None
    """None where the record does not say how it began."""
    began: datetime | None
    """None where the harness saw only its end."""
    ended: datetime | None = None
    before: int | None = None
    """The tokens the conversation held before it, where the record names them."""
    after: int | None = None
    """The tokens it left, where the record names them."""
    took: timedelta | None = None
    """How long it took, as the program records it; else `ended` less `began`."""


@dataclass(frozen=True)
class Background:
    """A command or a subagent the agent started in the background, still running."""

    id: str
    """The program's own id of it."""
    kind: BackgroundKind
    label: str
    """The command line, or what the subagent was asked to do, in a few words."""
    began: datetime


@dataclass(frozen=True)
class SideWork:
    compaction: Compaction | None = None
    """The newest compaction since the agent's program started: under way, or ended."""
    background: tuple[Background, ...] = ()
    """What runs in the background now, the oldest first."""


@runtime_checkable
class SideWorkSession(Protocol):
    """A session whose harness reads what its agent does beside its answers."""

    async def side_work(self) -> SideWork | None:
        """What the harness's record says now, at once; None while it can tell nothing."""
        ...


class Compacting(ApiModel):
    trigger: Trigger | None
    """`auto`: the agent began it by itself; `manual`: on request; null where not known."""
    since: datetime
    """When it began, or when the kernel first saw it where the harness does not say."""


class BackgroundTask(ApiModel):
    id: str
    kind: BackgroundKind
    """A `command` or a `subagent`."""
    label: str
    """The command line, or what the subagent was asked to do, on one line."""
    since: datetime


class SessionWork(ApiModel):
    """What a running agent does beside its answers to the person."""

    compacting: Compacting | None = Field(default=None, exclude_if=lambda value: value is None)
    """A compaction of the conversation under way, whoever started it."""
    background: list[BackgroundTask] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    """The commands and subagents still running in the background, the oldest first."""


def shown(work: SideWork | None, since: datetime) -> SessionWork | None:
    """What the session shows of `work`: nothing when nothing is under way. `since` is when
    a compaction whose start the harness did not see began, as the kernel first saw it."""
    if work is None:
        return None
    compaction, compacting = work.compaction, None
    if compaction is not None and compaction.ended is None:
        compacting = Compacting(trigger=compaction.trigger, since=compaction.began or since)
    background = [
        BackgroundTask(id=task.id, kind=task.kind, label=one_line(task.label), since=task.began)
        for task in work.background
    ]
    if compacting is None and not background:
        return None
    return SessionWork(compacting=compacting, background=background)


def one_line(label: str) -> str:
    return SPACES.sub(" ", label).strip()[:LABEL]

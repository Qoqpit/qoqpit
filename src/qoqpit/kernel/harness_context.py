"""How full a session's conversation is, as its harness's own record says: the tokens the
conversation held at its newest reply and the window the harness keeps it within.

A harness that reads both offers `ContextSession`. The kernel reads it beside the token
use, keeps the figures in the session's record, so that they outlast a restart, and shows
them in its info (`context`); where either figure cannot be established it shows none.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel


@dataclass(frozen=True)
class Context:
    """The figures a harness reads; None for one it cannot establish, never a guess."""

    used: int | None
    """The tokens the conversation held at its newest reply, or what a compaction left."""
    window: int | None
    """The tokens the session runs with: the window it compacts by itself in, where the
    harness has one, else its model's context window."""
    limit: int | None = None
    """Where the harness compacts by itself, below `window`; None where it does not."""


@runtime_checkable
class ContextSession(Protocol):
    """A session whose harness reads how full its conversation is."""

    async def context(self) -> Context | None:
        """The figures as the harness's record says now; None while it has read nothing
        yet, so that the figures kept from before stay."""
        ...


class ContextSize(ApiModel):
    """How full the session's conversation is, by its harness's own figures."""

    used: int = Field(ge=0)
    """The tokens the conversation held at its newest reply, or what a compaction left."""
    window: int = Field(gt=0)
    """The tokens the session runs with."""
    limit: int = Field(gt=0)
    """Where the harness compacts the conversation by itself; `window` where it does not."""
    at: datetime
    """When the figures last changed."""


def size_of(context: Context, at: datetime) -> ContextSize | None:
    """What the session shows of `context`: nothing unless both figures are known."""
    if context.used is None or context.window is None or context.window <= 0:
        return None
    limit = context.limit if context.limit is not None and context.limit > 0 else context.window
    return ContextSize(used=max(0, context.used), window=context.window, limit=limit, at=at)


def same_size(kept: ContextSize | None, new: ContextSize | None) -> bool:
    if kept is None or new is None:
        return kept is new
    return (kept.used, kept.window, kept.limit) == (new.used, new.window, new.limit)

"""How full a session's conversation is, as its harness's own record says: the tokens the
conversation held at its newest reply and the window the harness keeps it within, or else the
share of it that the harness's program itself reports.

A harness that reads them offers `ContextSession`. The kernel reads it beside the token use,
keeps the figures in the session's record, so that they outlast a restart, and shows them in
its info (`context`); where neither the window nor the program's own share is established it
shows none.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel

ShareOf = Literal["compaction", "window"]
"""What a program's own share is of: the size at which it compacts by itself, or its model's
whole context window."""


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
    share: float | None = None
    """The percentage of `share_of` the conversation holds, as the program itself reports it;
    shown where the window is not established, and never turned into a window."""
    share_of: ShareOf | None = None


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
    window: int | None = Field(default=None, gt=0)
    """The tokens the session runs with; null where only the program's own share is known."""
    limit: int | None = Field(default=None, gt=0)
    """Where the harness compacts the conversation by itself; `window` where it does not."""
    share: float | None = Field(default=None, ge=0)
    """The percentage of `shareOf` the conversation holds, as the program itself reports it."""
    share_of: ShareOf | None = None
    """`compaction`: of the size at which the agent compacts by itself, which it chooses;
    `window`: of its model's whole context window."""
    at: datetime
    """When the figures last changed."""


def size_of(context: Context, at: datetime) -> ContextSize | None:
    """What the session shows of `context`: the tokens with the window or with the program's
    own share; nothing without one of them."""
    window = context.window if context.window is not None and context.window > 0 else None
    shared = context.share is not None and context.share >= 0 and context.share_of is not None
    if context.used is None or (window is None and not shared):
        return None
    limit = None if window is None else context.limit if (context.limit or 0) > 0 else window
    share, share_of = (context.share, context.share_of) if shared else (None, None)
    used = max(0, context.used)
    return ContextSize(used=used, window=window, limit=limit, share=share, share_of=share_of, at=at)


def same_size(kept: ContextSize | None, new: ContextSize | None) -> bool:
    if kept is None or new is None:
        return kept is new
    return kept.model_dump(exclude={"at"}) == new.model_dump(exclude={"at"})

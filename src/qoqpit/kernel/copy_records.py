"""What is kept of a session that began in a copy of another's conversation (`copies.py`), a
side chat or a fork, in its record, and how the API shows a fork."""

from datetime import datetime

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.operation_keys import StartOperation


class SideOf(ApiModel):
    """What makes a session a side chat (`side_chats.py`): a copy of another session's
    conversation, shown beside it and never as a session of the list."""

    session: str
    """The session it is beside."""
    conversation: str
    """That session's conversation it is a copy of."""
    note: str
    """What its agent was told of being a copy, again on every launch where its harness
    needs that."""


class ForkOf(ApiModel):
    """What makes a session a fork (`forks.py`): a session of its own that went on from a
    copy of another session's conversation."""

    session: str
    """The session it was forked from."""
    name: str
    """That session's name when it was forked."""
    conversation: str
    """That session's conversation it is a copy of."""
    note: str
    """What its agent was told of being a copy, at its first launch; later launches and a
    switch of its agent launch it as any session (`copies.copying`)."""
    operation: StartOperation | None = Field(default=None, exclude_if=lambda value: value is None)
    """The key it was forked with, which a repeated fork finds it by."""


class Forked(ApiModel):
    """Where a fork's conversation was copied from, and when: what its chat holds from
    before is the copy."""

    session: str
    name: str
    at: datetime

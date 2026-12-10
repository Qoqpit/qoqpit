"""What is kept of a session's peek (`session_peeks.py`) in its record."""

from datetime import datetime

from qoqpit.kernel.api.table import ApiModel


class KeptPeek(ApiModel):
    """The two lines a peek wrote of a session's conversation."""

    conversation: str | None
    """The conversation they were written of; another conversation is written of anew."""
    about: str | None
    """What the session is about, written once from the conversation's start."""
    thread: str | None
    """Its latest task or thread and where it stands."""
    source: str
    """The digest of the latest messages `thread` was written from."""
    at: datetime

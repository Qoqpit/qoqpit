"""The waits of a Codex session, in seconds."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Timing:
    """Waits in seconds. The poll interval and screen read timeout are independent."""

    check: float = 1.0
    read_timeout: float = 1.0
    quiet: float = 2.0
    find: float = 10.0
    start: float = 10.0
    paste: float = 0.3
    end: float = 10.0

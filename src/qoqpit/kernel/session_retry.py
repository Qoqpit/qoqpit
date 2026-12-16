"""Looking again, now and then, for the agents of sessions whose place could not be reached
when the kernel started, such as a container whose Podman machine was not yet running. The
look is the one a restart makes: a session whose agent still runs is followed again, one whose
agent has stopped is marked so; nothing is ever launched."""

from typing import TYPE_CHECKING

import anyio

from qoqpit.kernel.session_recovery import UNREACHABLE, recover

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

PERIOD = 60.0
"""Seconds between two looks."""


async def look(sessions: "Sessions") -> None:
    """Look once for the agent of each session unknown for want of its place. The reason a
    session keeps, and when it began, stay as they were while the place is still out of reach."""
    for record in list(sessions.records.values()):
        before = sessions.reasons.get(record.id)
        if before is None or not before[0].startswith(UNREACHABLE) or not sessions.unknown(record):
            continue
        await recover(sessions, record)
        now = sessions.reasons.get(record.id)
        if now is not None and now[0] == before[0]:
            sessions.reasons[record.id] = before
        else:
            sessions.changed(record.id)


async def again(sessions: "Sessions", period: float = PERIOD) -> None:
    while True:
        await anyio.sleep(period)
        await look(sessions)

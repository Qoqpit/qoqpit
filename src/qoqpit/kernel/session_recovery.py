"""Opening a session again whose agent the kernel does not follow: after a restart, or when
the kernel lost it. The session is followed again when its agent still runs, and marked
`stopped` when its agent is known to have stopped; otherwise the reason it is unknown is
kept, and nothing is launched.
"""

import logging
from typing import TYPE_CHECKING

from qoqpit.kernel import session_records
from qoqpit.kernel.places import PlaceError
from qoqpit.kernel.session_end import terminal_alive
from qoqpit.kernel.session_placement import session_worker
from qoqpit.kernel.session_records import Opening, SessionRecord, now

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)
UNREACHABLE = "the place cannot be reached"


async def recover(sessions: "Sessions", record: SessionRecord) -> None:
    """Open the session again when its agent still runs, and note when it is known to have
    stopped."""
    available = sessions.sources.available(record)
    if isinstance(available, str):
        sessions.reasons[record.id] = (available, now())
        return
    harness, place = available
    if sessions.sources.offline(place) or session_records.asleep(record):
        sessions.stopped.add(record.id)
        return
    if record.launch is None:
        reason = session_records.START_UNCERTAIN
        if record.start_operation is None or record.start_operation.finished:
            reason = "the agent never started"
            sessions.stopped.add(record.id)
        sessions.reasons[record.id] = (reason, now())
        return
    try:
        worker = await session_worker(sessions, place, record)
        if worker is None or (
            harness.capabilities.terminal and not await terminal_alive(record, worker)
        ):
            sessions.reasons[record.id] = ("the agent stopped", record.active)
            sessions.stopped.add(record.id)
            return
        await sessions.open_session(Opening(record, harness, worker))
    except PlaceError as error:
        sessions.reasons[record.id] = (f"{UNREACHABLE}: {error}", now())
    except Exception as error:  # noqa: BLE001 - a session that cannot be opened again leaves the others to be recovered
        log.warning("session %s could not be opened again: %s", record.id, error)
        sessions.reasons[record.id] = (f"the harness could not open it: {error}", now())

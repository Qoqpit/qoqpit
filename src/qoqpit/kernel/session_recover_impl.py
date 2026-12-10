"""Recover a session after restart, moved from `Sessions._recover`."""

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


async def recover_session(sessions: "Sessions", record: SessionRecord) -> None:
    """After a restart, or when the kernel lost it: open a session again when its
    agent still runs, and note when it is known to have stopped."""
    available = sessions.sources.available(record)
    if isinstance(available, str):
        sessions.reasons[record.id] = (available, now())
        return
    harness, place = available
    if sessions.sources.offline(place):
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
        await sessions._open(Opening(record, harness, worker))  # noqa: SLF001 - delegated from Sessions
    except PlaceError as error:
        sessions.reasons[record.id] = (f"the place cannot be reached: {error}", now())
    except Exception as error:  # noqa: BLE001 - a session that cannot be opened again leaves the others to be recovered
        log.warning("session %s could not be opened again: %s", record.id, error)
        sessions.reasons[record.id] = (f"the harness could not open it: {error}", now())

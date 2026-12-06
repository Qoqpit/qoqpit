"""Ending a session's agent, confirming that it ended, and removing its launches."""

import logging
from contextlib import suppress

import anyio

from qoqpit.kernel.harnesses import Harness, HarnessSession, Running
from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.places import Place, PlaceError, TerminalNotFoundError
from qoqpit.kernel.session_kinds import kind_launch
from qoqpit.kernel.session_logins import login_folder
from qoqpit.kernel.session_records import SessionRecord, refused
from qoqpit.kernel.session_sources import launch_folder

log = logging.getLogger(__name__)

END_TIME = 30
"""Seconds a harness has to end an agent that runs without a terminal."""


async def remove_terminal(place: Place, name: str) -> None:
    with suppress(TerminalNotFoundError):
        await place.end(name)


async def end_agent(
    record: SessionRecord, harness: Harness, place: Place, live: HarnessSession | None
) -> None:
    """End the agent and return once that is confirmed: its terminal is gone, or its
    harness, followed now (`live`) or opened again for it, has ended it."""
    try:
        if record.terminal is not None:
            await remove_terminal(place, record.terminal)
        elif record.launch is not None:
            with anyio.fail_after(END_TIME):
                if live is not None:
                    await live.end()
                    return
                running = Running(record.id, record.launch.launch(), None)
                async with harness.open(running, place) as session:
                    await session.end()
    except Exception as error:
        raise refused(f"the agent did not end: {error}", id=record.id) from error


async def discard(place: Place, id: str) -> None:
    """Remove the session's launch folders: the harness's, the kind's, the source's and
    the messages'."""
    for launch in (id, kind_launch(id), launch_folder(id), message_launch(id), login_folder(id)):
        try:
            await place.discard(launch)
        except PlaceError as error:
            log.warning("the files of session %s were left in its place: %s", id, error)

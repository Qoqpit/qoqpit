"""Ending a session's agent, and confirming that it ended."""

from contextlib import suppress

import anyio

from qoqpit.kernel.harnesses import Harness, HarnessSession, Running
from qoqpit.kernel.places import Place, TerminalNotFoundError
from qoqpit.kernel.session_records import SessionRecord, refused

END_TIME = 30
"""Seconds a harness has to end an agent that runs without a terminal."""


async def end_agent(
    record: SessionRecord, harness: Harness, place: Place, live: HarnessSession | None
) -> None:
    """End the agent and return once that is confirmed: its terminal is gone, or its
    harness, followed now (`live`) or opened again for it, has ended it."""
    try:
        if record.terminal is not None:
            with suppress(TerminalNotFoundError):
                await place.end(record.terminal)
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

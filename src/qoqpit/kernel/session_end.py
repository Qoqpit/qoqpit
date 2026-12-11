"""Ending a session's agent, confirming that it ended, and removing its launches."""

import logging
from collections.abc import Collection
from contextlib import suppress

import anyio

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.attachments import attachment_launch
from qoqpit.kernel.container_worker import ContainerWorker
from qoqpit.kernel.harnesses import Harness, HarnessSession, Running, SourceLaunch
from qoqpit.kernel.message_records import answers_launch, message_launch, outbox_launch
from qoqpit.kernel.places import (
    Place,
    PlaceError,
    TerminalFolderMissingError,
    TerminalNotFoundError,
)
from qoqpit.kernel.session_isolation import isolation_folder
from qoqpit.kernel.session_kinds import kind_launch
from qoqpit.kernel.session_logins import login_folder
from qoqpit.kernel.session_records import SessionRecord, refused
from qoqpit.kernel.session_sources import launch_folder, scrub
from qoqpit.kernel.terminal_launch import (
    end_pending,
    needs_pending_end,
    never_placed,
    witness_folder,
)
from qoqpit.kernel.worktrees import Worktree, WorktreeError, physical_folder
from qoqpit.kernel.worktrees import finish as finish_worktree

log = logging.getLogger(__name__)

END_TIME = 30
"""Seconds a harness has to end an agent that runs without a terminal."""


def handover_launch(session: str) -> str:
    """The launch whose folder of the place holds the session's earlier conversation for the
    agent a switch started (`session_switch.py`)."""
    return f"{session}-handover"


async def remove_terminal(place: Place, name: str) -> None:
    with suppress(TerminalNotFoundError):
        await place.end(name)


async def terminal_alive(record: SessionRecord, place: Place) -> bool:
    return any(t.name == record.terminal and t.alive for t in await place.terminals())


def start_refusal(
    error: Exception, retained: Worktree | None, needs: SourceLaunch | None, place: str
) -> RpcError:
    why = str(error) if isinstance(error, WorktreeError) else f"the agent did not start: {error}"
    if isinstance(error, TerminalFolderMissingError):
        why = f"{why} on {place}"
    if retained is None:
        return refused(scrub(why, needs))
    return refused(scrub(f"{why}. The worktree remains at {retained.path}", needs))


async def end_agent(
    record: SessionRecord,
    harness: Harness,
    place: Place | None,
    live: HarnessSession | None,
) -> None:
    """End the agent and return once that is confirmed: its terminal is gone, or its
    harness, followed now (`live`) or opened again for it, has ended it."""
    if needs_pending_end(record):
        if not await never_started(record, harness, place):
            await end_pending(record, place)
        return
    if place is None:
        return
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


async def never_started(record: SessionRecord, harness: Harness, place: Place | None) -> bool:
    """Whether the agent of an unfinished start certainly never started: its place was never
    asked for its terminal, and no terminal there has the session's name."""
    terminal = harness.capabilities.terminal
    if place is None or not never_placed(record, place, terminal=terminal):
        return False
    return all(listed.name != record.id for listed in await place.terminals())


async def end_workspace(
    place: Place, worktree: Worktree, record: SessionRecord, records: Collection[SessionRecord]
) -> Worktree:
    places = {record.place, place.id}
    folders = dict.fromkeys(
        other.folder
        for other in records
        if other.id != record.id and other.place in places and other.ended is None
    )
    for folder in folders:
        try:
            path = await physical_folder(place, folder)
        except (OSError, PlaceError, UnicodeError, WorktreeError):
            return worktree.model_copy(
                update={"reason": "the folders of other sessions could not be verified"}
            )
        if path.is_relative_to(worktree.path):
            return worktree.model_copy(update={"reason": "another session uses this checkout"})
    return await finish_worktree(place, worktree)


async def discard(place: Place, record: SessionRecord) -> None:
    """Remove the session's launch folders, its attached files' among them, and any isolated
    settings."""
    id = record.id
    folders = [id, kind_launch(id), launch_folder(id), message_launch(id), login_folder(id)]
    folders += [outbox_launch(id), answers_launch(id), handover_launch(id)]
    folders.extend(attachment_launch(id, file) for file in record.attachments)
    if record.start_operation is not None and not isinstance(place, ContainerWorker):
        folders.append(witness_folder(id))
    if record.run_in_proot:
        folders.append(isolation_folder(id))
    for launch in folders:
        try:
            await place.discard(launch)
        except PlaceError as error:
            log.warning("the files of session %s were left in its place: %s", id, error)

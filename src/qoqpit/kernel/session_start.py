"""Reserve and open a newly created session and, when requested, its Git worktree."""

from typing import TYPE_CHECKING
from uuid import uuid4

import anyio

from qoqpit.kernel import session_records, worktrees
from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.full_folders import resolved
from qoqpit.kernel.harnesses import HarnessError
from qoqpit.kernel.operation_keys import StartOperation
from qoqpit.kernel.places import (
    Place,
    PlaceError,
    TerminalFolderMissingError,
    TerminalProgramMissingError,
)
from qoqpit.kernel.session_end import discard, start_refusal
from qoqpit.kernel.session_isolation import require_proot
from qoqpit.kernel.session_kinds import KindSnapshot
from qoqpit.kernel.session_placement import launch_worker, release, worktree_host
from qoqpit.kernel.session_records import (
    NewSession,
    Opening,
    SessionInfo,
    SessionRecord,
    now,
    refused,
)
from qoqpit.kernel.session_sources import Choice, scrub
from qoqpit.kernel.ssh_place import WorkerPlace
from qoqpit.kernel.terminal_launch import never_placed

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions


async def create(sessions: "Sessions", params: NewSession) -> SessionInfo:
    operation = params.operation()
    if previous := repeated(sessions, operation):
        return previous
    snapshot = None if params.kind is None else await sessions.kinds.take(params.kind)
    kind_harness = snapshot.harness if snapshot else None
    harness, place, choice = await sessions.sources.for_creation(params, kind_harness)
    if params.trust_workspace and not harness.capabilities.workspace_trust_on_start:
        raise refused("this harness does not accept workspace trust on Start")
    if isinstance(place, ContainerPlace):
        if params.run_in_proot:
            raise refused("PRoot cannot be selected for a container session")
        if params.workspace != "worktree":
            raise refused("a container session needs a separate Git worktree")
        try:
            await place.check()
        except PlaceError as error:
            raise refused(str(error)) from error
    elif params.run_in_proot:
        try:
            await require_proot(place, harness)
        except HarnessError as error:
            raise refused(str(error)) from error
    sessions.sources.require_place_running(place.id)
    host = worktree_host(place)
    # Only the full path is kept, taken from the place's home as its agent's terminal takes it.
    folder = await resolved(host, params.folder, place=place.id)
    params = params.model_copy(update={"folder": folder})
    id = uuid4().hex
    worktree = await session_records.plan_worktree(params, host, id)
    async with sessions.record_lock:
        if previous := repeated(sessions, operation):
            return previous
        sessions.sources.require_place_running(place.id)
        moment = now()
        taken = {session.name for session in sessions.records.values()}
        record = SessionRecord(
            id=id,
            name=params.name or session_records.default_name(harness.name, taken),
            named_by="person" if params.name else "qoqpit",
            harness=harness.id,
            place=place.id,
            kind=params.kind,
            kind_version=snapshot.version if snapshot else None,
            folder=worktree.path if worktree is not None else params.folder,
            worktree=worktree,
            run_in_proot=params.run_in_proot,
            source=choice.source.id,
            model=choice.model,
            resolved_model=choice.resolved,
            effort=choice.starting.effort,
            asked_effort=choice.starting.effort,
            permission_mode=choice.starting.permission_mode,
            compact=choice.starting.compact,
            created=moment,
            active=moment,
            start_operation=operation,
        )
        await sessions.keep_records({**sessions.records, id: record})
        sessions.starting.add(id)
    opening = Opening(record, harness, place, trust_workspace=params.trust_workspace)
    message = await opening_message(sessions, params)
    await start(sessions, opening, snapshot, choice, message)
    return sessions.info(id)


async def opening_message(sessions: "Sessions", params: NewSession) -> str | None:
    """The given first message, else the one the session's kind opens with."""
    if params.message is not None:
        return params.message
    return await sessions.kinds.start_message(params.kind)


def placed_nothing(sessions: "Sessions", opening: Opening, worker: Place | None) -> bool:
    record = sessions.record(opening.record.id)
    return never_placed(record, worker, terminal=opening.harness.capabilities.terminal)


def repeated(sessions: "Sessions", operation: StartOperation | None) -> SessionInfo | None:
    id = session_records.repeated_start(sessions.records.values(), operation, sessions.starting)
    return None if id is None else sessions.info(id)


async def start(
    sessions: "Sessions",
    opening: Opening,
    snapshot: KindSnapshot | None,
    choice: Choice,
    message: str | None,
) -> None:
    record, harness, place = opening.record, opening.harness, opening.place
    worktree = record.worktree
    needs = None
    added = False
    worker = None if isinstance(place, ContainerPlace) else place
    preparing_folder = False
    attempted = False
    host = worktree_host(place)
    try:
        if worktree is None and harness.capabilities.terminal and isinstance(place, WorkerPlace):
            preparing_folder = True
            await place.ensure_session_folder(record.folder)
            preparing_folder = False
        added = await worktrees.add(host, worktree)
        sessions.changed(record.id)
        worker = await launch_worker(sessions, place, record)
        needs = await sessions.sources.needs(choice, harness.id, worker, record.id)
        attempted = True
        awaiting = Opening(record, harness, worker, trust_workspace=opening.trust_workspace)
        await sessions.launch(awaiting, snapshot, needs)
        if record.start_operation is not None:
            await finish(sessions, record, message)
    except (Exception, anyio.get_cancelled_exc_class()) as error:
        # A terminal harness's start that never asked its place for the terminal launched
        # nothing, so it is refused and forgotten like any other.
        uncertain = (
            not preparing_folder
            and (attempted or not isinstance(place, ContainerPlace))
            and not (attempted and placed_nothing(sessions, opening, worker))
        )
        if (
            record.start_operation is not None
            and uncertain
            and not isinstance(error, (TerminalFolderMissingError, TerminalProgramMissingError))
        ):
            reason = scrub(f"{session_records.START_UNCERTAIN}: {error}", needs)
            sessions.reasons[record.id] = (reason, now())
            sessions.starting.discard(record.id)
            sessions.changed(record.id)
            if not isinstance(error, Exception):
                raise
            raise refused(reason, id=record.id, operation="uncertain") from error
        with anyio.CancelScope(shield=True):
            if worker is not None and not preparing_folder:
                await discard(worker, record)
            await release(sessions, place, record)
            retained = await worktrees.rollback(
                host,
                worktree if added else None,
                launched=sessions.record(record.id).launch is not None,
            )
            async with sessions.record_lock:
                await sessions.forget_record(record.id)
                await sessions.kinds.forget(record.kind_version, sessions.records)
        sessions.removed(record.id)
        if not isinstance(error, Exception):
            raise
        raise start_refusal(error, retained, needs, place.name) from error
    finally:
        sessions.starting.discard(record.id)
    if record.start_operation is None and message is not None:
        await sessions.send(record.id, message)
    sessions.changed(record.id)


async def finish(sessions: "Sessions", record: SessionRecord, message: str | None) -> None:
    if message is not None:
        await sessions.send(record.id, message)
    operation = record.start_operation
    if operation is not None:
        await sessions.update(
            record.id, start_operation=operation.model_copy(update={"finished": True})
        )

"""A session's folder as one full path on its place, taken from the place's home folder.

An agent's terminal starts in a relative folder taken from the folder its place starts
terminals in, the place's home folder (an SSH place's own starting folder), and in `~` as the
account's home. The kernel turns a folder typed for a place into that same full path before
anything starts there, and keeps only the full path, so that every reader of a session's
folder (its files, its terminals, its worktree, its messages and notes) uses the one path and
none resolves it against the kernel's own working folder. A record kept with a relative folder
is settled once: its folder is taken from its place's home and the record kept again with the
full path, when the kernel runs and else when the folder is first read.
"""

import logging
from contextlib import suppress
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_placement import worktree_host
from qoqpit.kernel.session_records import SessionRecord, refused
from qoqpit.kernel.ssh_place import WorkerPlace

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

# Run on the place, from the folder its terminals start in, with the folder as its argument.
FULL_FOLDER = (
    "import os, sys\n"
    "sys.stdout.buffer.write(os.fsencode(os.path.abspath(os.path.expanduser(sys.argv[1]))))\n"
)
TIME_LIMIT = 10.0
"""Seconds the place has to tell a full path."""


def full(folder: str) -> bool:
    """Whether `folder` is a full path already."""
    return PurePosixPath(folder).is_absolute()


async def full_folder(place: Place, folder: str) -> str:
    """`folder` as the full path an agent's terminal on `place` starts in: itself when it is
    one, else taken from the place's home folder, `~` as the account's home; `PlaceError`
    when the place cannot tell it."""
    if "\0" in folder:
        raise PlaceError("a folder's name cannot hold a NUL")
    if full(folder):
        return folder
    host = worktree_host(place)
    command = ["python3", "-I", "-c", FULL_FOLDER, folder]
    try:
        if isinstance(host, WorkerPlace):
            # The worker's own `run`, from the folder its terminals start in; the local
            # place's would take a relative folder from the kernel's working folder.
            result = await WorkerPlace.run(host, command, TIME_LIMIT)
        else:
            result = await host.run(command, TIME_LIMIT)
    except OSError as error:
        raise PlaceError(str(error)) from error
    if result.timed_out:
        raise PlaceError(f"{host.name} took too long to find the folder {folder}")
    try:
        path = result.stdout.decode() if result.exit_code == 0 else ""
    except UnicodeDecodeError:
        path = ""
    if not full(path):
        reason = result.stderr.decode(errors="replace").strip() or "it gave no full path"
        raise PlaceError(f"{host.name} could not find the folder {folder}: {reason}")
    return path


async def resolved(place: Place, folder: str, /, **data: str) -> str:
    """`full_folder`, a failure refused with the reason and `data`."""
    try:
        return await full_folder(place, folder)
    except PlaceError as error:
        raise refused(str(error), **data) from error


async def full_record(sessions: "Sessions", id: str) -> SessionRecord:
    """The session's record with its folder as a full path: one kept with a relative folder
    is settled on its place, kept so once, and refused with the reason while its place
    cannot tell it."""
    record = sessions.record(id)
    if full(record.folder):
        return record
    place = sessions.sources.place(record.place)
    sessions.sources.require_place_running(place.id)
    folder = await resolved(place, record.folder, id=id)
    async with sessions.record_lock:
        record = sessions.record(id)
        if full(record.folder):
            return record
        fields: dict[str, Any] = {"folder": folder}
        if record.launch is not None and not full(record.launch.folder):
            fields["launch"] = record.launch.model_copy(update={"folder": folder})
        record = record.model_copy(update=fields)
        await sessions.keep_records({**sessions.records, id: record})
    log.info("session %s: its folder is kept as %s", id, folder)
    sessions.changed(id)
    return record


async def settle(sessions: "Sessions") -> None:
    """Settle every record kept with a relative folder whose place can tell it now; the
    others are settled when their folder is first read."""
    for record in list(sessions.records.values()):
        if not full(record.folder):
            with suppress(RpcError):
                await full_record(sessions, record.id)

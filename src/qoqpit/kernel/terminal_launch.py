"""Find and stop the terminal of a launch whose reply the kernel never received."""

import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from uuid import uuid4

import anyio

from qoqpit.kernel.places import Place, PlaceError, TerminalSpec
from qoqpit.kernel.session_records import PendingTerminal, SessionRecord, TerminalProcess, refused
from qoqpit.kernel.ssh_place import WorkerPlace

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

OWNER = "QOQPIT_TERMINAL_OWNER"
RECHECK = 0.05
END_WAIT = 2
TERMINAL_FIELDS = (
    "session_name",
    "session_id",
    OWNER,
    "pane_pid",
    "pane_dead",
    "session_windows",
    "window_panes",
)
IDENTITY = "\t".join("#{" + field + "}" for field in TERMINAL_FIELDS)
BOOT_ID = "/proc/sys/kernel/random/boot_id"
PROC_START = 19
# The launch wrapper runs this after the worker authenticates its socket peer,
# in the same process that will exec the agent. A later execution cannot replace it.
WITNESS = b"""\
import json
import os
from pathlib import Path

try:
    boot = Path('/proc/sys/kernel/random/boot_id').read_text(encoding='ascii').strip()
    stat = Path('/proc/self/stat').read_bytes().rpartition(b')')[2].split()
except FileNotFoundError:
    pass
else:
    destination = Path(__file__).with_name('process.json')
    with destination.open('x', encoding='ascii') as marker:
        json.dump({'pid': os.getpid(), 'boot': boot, 'started': stat[19].decode('ascii')}, marker)
"""


def witness_folder(session: str) -> str:
    return f"{session}-terminal"


@dataclass(frozen=True)
class Target:
    session: str
    pid: int
    dead: bool


async def mark_launch(
    sessions: "Sessions", record: SessionRecord, place: Place, spec: TerminalSpec
) -> TerminalSpec:
    if (
        record.launch is not None
        or record.start_operation is None
        or not isinstance(place, WorkerPlace)
    ):
        return spec
    folder = await place.prepare(witness_folder(record.id), {"witness.py": WITNESS})
    pending = PendingTerminal(owner=uuid4().hex, witness=f"{folder}/process.json")
    await sessions.update(record.id, pending_terminal=pending)
    return replace(spec, launch_owner=pending.owner, launch_witness=f"{folder}/witness.py")


def needs_pending_end(record: SessionRecord) -> bool:
    operation = record.start_operation
    return record.launch is None and operation is not None and not operation.finished


def never_placed(record: SessionRecord, place: Place | None, *, terminal: bool) -> bool:
    """Whether an unfinished start never asked its place for the agent's terminal: on a worker
    place, a terminal harness's start marks the pending terminal before it asks."""
    return (
        terminal
        and isinstance(place, WorkerPlace)
        and needs_pending_end(record)
        and record.pending_terminal is None
    )


async def target_of(place: WorkerPlace, name: str, owner: str) -> Target | None:
    try:
        shown = await place.ask("tmux", "list-panes", "-a", "-F", IDENTITY)
    except PlaceError as error:
        if str(error) in {
            "no server running on tmux.sock",
            "error connecting to tmux.sock (No such file or directory)",
        }:
            return None
        raise
    entries = [line.split("\t") for line in shown.splitlines()]
    if any(len(entry) != len(TERMINAL_FIELDS) for entry in entries):
        raise PlaceError("the terminal identity could not be read")
    for entry in entries:
        found, session, actual, pid, dead, windows, panes = entry
        if found != name or actual != owner:
            continue
        if windows != "1" or panes != "1" or not re.fullmatch(r"\$[0-9]+", session):
            raise PlaceError(
                "the terminal layout changed and its agent cannot be identified safely"
            )
        return Target(session, int(pid), dead == "1")
    return None


async def process_started(place: WorkerPlace, pid: int) -> str | None:
    try:
        stat = await place.read_file(f"/proc/{pid}/stat")
    except FileNotFoundError:
        return None
    fields = stat.rpartition(b")")[2].split()
    if len(fields) <= PROC_START:
        raise PlaceError("the worker could not read the agent's process identity")
    return None if fields[0] in {b"Z", b"X"} else fields[PROC_START].decode("ascii")


async def boot_id(place: WorkerPlace) -> str:
    value = (await place.read_file(BOOT_ID)).decode("ascii").strip()
    if not value:
        raise PlaceError("the worker could not identify its current boot")
    return value


async def stop_target(place: WorkerPlace, target: Target, owner: str) -> None:
    matches = (
        "#{&&:#{==:#{" + OWNER + "}," + owner + "},"
        "#{&&:#{==:#{pane_pid}," + str(target.pid) + "},"
        "#{&&:#{==:#{pane_dead}," + str(int(target.dead)) + "},"
        "#{&&:#{==:#{session_windows},1},#{==:#{window_panes},1}}}}}"
    )
    changed = await place.ask(
        "tmux",
        "if-shell",
        "-F",
        "-t",
        f"{target.session}:",
        matches,
        f"kill-session -t '{target.session}'",
        "display-message -p changed",
    )
    if changed.strip():
        raise PlaceError("the terminal changed before it could be ended")


async def confirm_stopped(place: WorkerPlace, process: TerminalProcess) -> None:
    if await boot_id(place) != process.boot:
        raise PlaceError("the worker is on a different boot from the recorded process")
    with anyio.move_on_after(END_WAIT):
        for _ in range(int(END_WAIT / RECHECK)):
            if await process_started(place, process.pid) != process.started:
                return
            await anyio.sleep(RECHECK)
    raise PlaceError("the agent process is still running")


async def terminate_pending(place: Place | None, name: str, owner: str, witness: str) -> None:
    if not isinstance(place, WorkerPlace):
        raise PlaceError("the place worker could not be reached")
    try:
        process = TerminalProcess.model_validate_json(await place.read_file(witness))
    except FileNotFoundError:
        raise PlaceError("the original launch's process identity is not available") from None
    if await boot_id(place) != process.boot:
        raise PlaceError("the worker is on a different boot from the recorded process")
    target = await target_of(place, name, owner)
    started = await process_started(place, process.pid)
    if target is None:
        if started == process.started:
            raise PlaceError("the session's own terminal could not be identified")
        return
    if target.pid != process.pid or (not target.dead and started != process.started):
        raise PlaceError("the terminal's process changed")
    await stop_target(place, target, owner)
    await confirm_stopped(place, process)


async def end_pending(record: SessionRecord, place: Place | None) -> None:
    pending = record.pending_terminal
    if pending is None or pending.witness is None:
        raise refused(
            "this launch has no verified terminal identity. Find and stop the original agent "
            "directly on its computer if you can identify it. The session record is kept.",
            id=record.id,
        )
    try:
        await terminate_pending(place, record.id, pending.owner, pending.witness)
    except (OSError, PlaceError, ValueError) as error:
        raise refused(
            f"the agent's end could not be confirmed: {error}. "
            "Check the original agent on its computer. If you can identify it and it is still "
            "running, stop it there. Then retry End.",
            id=record.id,
        ) from error

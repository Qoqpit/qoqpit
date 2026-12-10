"""The set-up checklist of Settings → Set-up: one line per thing Qoqpit needs or can use,
each saying whether it is ready, missing or broken, why, and what to do.

The lines come from the parts themselves, and this module holds no list of its own: a
harness reports what it found of its program through `CheckedHarness` (harness_setup.py),
a place its reachability through its contract, the data copy its status, and a plugin
adds its own lines by contributing a `SetupSource` to `SETUP`. The voice is the page's,
since only the browser knows whether it has speech. Checking costs nothing and changes
nothing: no model call, no machine woken, no sign-in started, no file written.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal, Protocol, runtime_checkable

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data_copy import CopyStatus
from qoqpit.kernel.kinds import Kind
from qoqpit.kernel.place_lifecycle import MachineState
from qoqpit.kernel.places import PlaceState

State = Literal["ready", "missing", "broken", "unknown"]
"""Ready works; missing is not set up or not there, which is no fault; broken was set up
and fails; unknown cannot be told without a cost."""
Group = Literal["harness", "place", "copy", "plugin"]


class SetupButton(ApiModel):
    """Where Qoqpit leads to what the line asks: a Settings page, or an address opened
    in a new tab."""

    label: str
    page: str | None = None
    url: str | None = None


class SetupLine(ApiModel):
    id: str
    """Unique among the lines, such as "tasks.github"."""
    title: str
    state: State
    reason: str
    """What was found, in words: why the line is in its state."""
    todo: str | None = None
    """What to do, in words; None when nothing is to be done."""
    button: SetupButton | None = None
    group: Group = "plugin"
    """Set by the kernel: what kind of part the line is about."""
    owner: str = ""
    """Set by the kernel: the plugin that gives the part, or "kernel"."""


class SetupList(ApiModel):
    lines: list[SetupLine]


@runtime_checkable
class SetupSource(Protocol):
    """Gives a plugin's own lines: what it needs to work, checked for free. `id` is
    unique among the sources; `lines` is read each time the Set-up page is shown, and
    every thirty seconds for the warning sign by Settings, so it must cost nothing."""

    @property
    def id(self) -> str: ...

    async def lines(self) -> Sequence[SetupLine]: ...


SETUP: Kind[SetupSource] = Kind("setup", SetupSource, lambda source: source.id)

PHASES = {
    "starting": "starting",
    "stopping": "stopping",
    "stopped": "stopped",
    "deleting": "being deleted",
    "gone": "gone",
    "unknown": "in a state its provider does not say",
}


def place_line(
    id: str, name: str, state: PlaceState | None, machine: MachineState | None, page: str
) -> SetupLine:
    """The line of a place: ready when it can be reached, broken when it cannot while it
    is meant to run, missing when it cannot work on this computer, and unknown while its
    machine is not running, which is not woken to check (`state` is None then)."""
    line = SetupLine(id=f"place.{id}", title=name, state="ready", reason="Reachable.")
    if machine is not None and machine.phase != "running":
        phase = PHASES.get(machine.phase, machine.phase)
        return line.model_copy(
            update={
                "state": "unknown",
                "reason": f"Its machine is {phase}, and checking does not wake it.",
                "todo": "It is checked again once its machine runs.",
            }
        )
    if state is None or state.reachable:
        return line
    why = (state.reason or "no reason given").rstrip(".")
    if state.unavailable:
        return line.model_copy(
            update={
                "state": "missing",
                "reason": f"Unavailable on this computer. {why}.",
                "todo": "Needed only to run sessions there.",
            }
        )
    return line.model_copy(
        update={
            "state": "broken",
            "reason": f"Cannot be reached: {why}.",
            "todo": "Check its machine and its connection, then check again.",
            "button": SetupButton(label="Open its settings", page=page),
        }
    )


def unused_place(line: SetupLine) -> SetupLine:
    """A place no session works in and the kernel has not reached: one that cannot be
    reached is missing then, not broken."""
    if line.state != "broken":
        return line
    reason = line.reason.replace("Cannot be reached", "Not available", 1)
    todo = "Needed only to work there; nothing uses it now."
    return line.model_copy(update={"state": "missing", "reason": reason, "todo": todo})


def copy_line(status: CopyStatus) -> SetupLine:
    """The line of the copy of the data outside this computer."""
    line = SetupLine(
        id="copy",
        title="Copy of the data outside this computer",
        state="ready",
        reason="",
        button=SetupButton(label="Open Backups", page="backups"),
    )
    if not status.configured:
        return line.model_copy(
            update={
                "state": "missing",
                "reason": "No copy is kept: what Qoqpit keeps is only on this computer.",
                "todo": "Name a Git repository for the copy in Backups.",
            }
        )
    if status.last_failure is not None:
        return line.model_copy(
            update={
                "state": "broken",
                "reason": f"The last copy failed: {status.last_failure}",
                "todo": "Fix what the failure names; the copy is tried again after a change.",
            }
        )
    if status.last_success is None:
        return line.model_copy(
            update={
                "state": "unknown",
                "reason": "Set up, but no copy has been made yet.",
                "todo": "The first copy is made after the next change.",
            }
        )
    return line.model_copy(
        update={"reason": f"Copied last {moment(status.last_success)}.", "button": None}
    )


def moment(at: datetime) -> str:
    at = at.astimezone(UTC)
    return f"on {at:%Y-%m-%d} at {at:%H:%M} UTC"


def check_failed(id: str, title: str, error: BaseException) -> SetupLine:
    """The line of a part whose check failed or took too long."""
    why = "it took too long" if isinstance(error, TimeoutError) else f"{error}"
    return SetupLine(
        id=id,
        title=title,
        state="unknown",
        reason=f"Its check failed: {why or type(error).__name__}.",
    )

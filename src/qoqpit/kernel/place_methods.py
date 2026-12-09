"""The public place lifecycle, the list of places, a short command run in a place, and the
coordination with sessions."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from qoqpit.kernel import session_files
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, ApiModel, Namespace, NoParams, RpcError
from qoqpit.kernel.folders import declare_folders
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.place_lifecycle import (
    LIFECYCLE_PROVIDERS,
    OFFLINE,
    Action,
    DescribedPlace,
    LifecycleError,
    MachineDescription,
    MachineState,
    ManagedPlace,
    ProviderInfo,
    RemovablePlace,
)
from qoqpit.kernel.places import PLACES, Place, PlaceError, PlaceState
from qoqpit.kernel.session_records import now, refused
from qoqpit.kernel.terminal_wire import PlaceEntry

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

PHASE_CHANGED = "kernel.places.phase.changed"
PLACES_CHANGED = "kernel.places.changed"
LONGEST_RUN = 30.0
"""The most seconds `kernel.places.run` lets a command run."""
OUTPUT_LIMIT = 65536
"""The most bytes of a command's output and of its errors `kernel.places.run` gives."""


class PlaceID(ApiModel):
    id: str


class PlacePhase(PlaceID):
    name: str
    machine: MachineState


class PlaceOutcome(PlaceID):
    name: str
    machine: MachineState | None = None
    """Its machine's phase; None for a place without a machine."""


class PlaceList(ApiModel):
    places: list[PlaceEntry]


class CreatePlace(MachineDescription):
    provider: str


class DeletePlace(PlaceID):
    end_sessions: bool = False


class Providers(ApiModel):
    providers: list[ProviderInfo]


class RunCommand(ApiModel):
    place: str
    command: list[str] = Field(min_length=1)
    """The program and its arguments, not a shell line."""
    folder: str | None = None
    """Where it runs; the place's own default when None."""
    time_limit: Annotated[float, Field(gt=0, le=LONGEST_RUN)] = 10.0
    """Seconds after which the command is stopped."""


class CommandOutcome(ApiModel):
    exit_code: int | None
    """None when the command was stopped for running past its time limit."""
    timed_out: bool
    stdout: str
    stderr: str
    """Each read as UTF-8, a byte it cannot read replaced, and cut after its first
    65536 bytes."""


def phase_of(place: ManagedPlace) -> PlacePhase:
    return PlacePhase(id=place.id, name=place.name, machine=place.machine)


def outcome_of(place: Place) -> PlaceOutcome:
    machine = place.machine if isinstance(place, ManagedPlace) else None
    return PlaceOutcome(id=place.id, name=place.name, machine=machine)


def kept_from_change(place: Place, action: Action) -> str | None:
    """Why the place may not take `action`, or None."""
    about = place.about if isinstance(place, DescribedPlace) else None
    if action != "start" and (
        (isinstance(place, ManagedPlace) and place.machine.protected) or (about and about.own)
    ):
        return "this machine may be running the kernel"
    if action == "delete" and about is not None and about.delete is None:
        return "Qoqpit did not make this place, so it does not delete it"
    if action == "delete" and not isinstance(place, (ManagedPlace, RemovablePlace)):
        return "this place cannot be deleted"
    return None


@contextmanager
def lifecycle_errors() -> Iterator[None]:
    try:
        yield
    except LifecycleError as error:
        raise RpcError(
            REFUSED, "Place lifecycle refused", {"reason": str(error), **error.details}
        ) from None


async def change(sessions: "Sessions", place: Place, action: Action, *, end: bool) -> None:
    if (reason := kept_from_change(place, action)) is not None:
        raise refused(reason, place=place.id)
    if place.id in sessions.sources.changing:
        raise refused("a lifecycle operation is already in progress", place=place.id)
    records = [
        record
        for record in sessions.records.values()
        if record.place == place.id and record.ended is None
    ]
    if any(record.id in sessions.starting or record.id in sessions.ending for record in records):
        raise refused("a session is starting or ending on this place", place=place.id)
    managed = place if isinstance(place, ManagedPlace) else None
    sessions.sources.changing.add(place.id)
    try:
        settled = managed is not None and managed.machine.phase in (*OFFLINE, "deleting")
        if action == "delete" and not settled:
            pending = [record for record in records if record.id not in sessions.stopped]
            if pending and not end:
                raise refused("sessions may still be running on this place", place=place.id)
            for record in pending:
                await sessions.end(record.id)
        with lifecycle_errors():
            if managed is not None:
                await managed.change(action)
            elif isinstance(place, RemovablePlace):
                await place.remove()
    finally:
        sessions.sources.changing.remove(place.id)


async def run(sessions: "Sessions", params: RunCommand) -> CommandOutcome:
    place = sessions.sources.place(params.place)
    sessions.sources.require_place_running(place.id)
    try:
        result = await place.run(params.command, params.time_limit, params.folder)
    except (OSError, PlaceError) as error:
        raise refused(str(error) or type(error).__name__, place=place.id) from None
    return CommandOutcome(
        exit_code=result.exit_code,
        timed_out=result.timed_out,
        stdout=result.stdout[:OUTPUT_LIMIT].decode(errors="replace"),
        stderr=result.stderr[:OUTPUT_LIMIT].decode(errors="replace"),
    )


def declare_run(kernel: Namespace, sessions: "Sessions") -> None:
    @kernel.method("places.run")
    async def run_command(params: RunCommand) -> CommandOutcome:
        """Run a short command in a place to its end, or stop it after its time limit, at
        most 30 seconds. A machine that does not run is refused, never started for it, as
        is a place that cannot be reached, with the reason."""
        return await run(sessions, params)


def declare_making(kernel: Namespace, contributions: Contributions, sessions: "Sessions") -> None:
    @kernel.method("places.list")
    async def list_places(_params: NoParams) -> PlaceList:
        """Every place, reachable or not and why, with the plugin that gives it and what it
        says of itself: its kind, a line about it, and whether Qoqpit may delete it. A
        disconnected remote place is listed from what is known without connecting, and one
        that does not answer within five seconds as unreachable."""
        return PlaceList(places=(await sessions.terminals.listing()).places)

    @kernel.method("places.providers")
    async def providers(_params: NoParams) -> Providers:
        """The configured lifecycle providers, the accounts they act as, and the form each
        makes a new place from."""
        return Providers(
            providers=[
                item.implementation.info
                for _, item in sorted(contributions.of(LIFECYCLE_PROVIDERS).items())
            ]
        )

    @kernel.method("places.create", finish_on_disconnect=True)
    async def create(params: CreatePlace) -> PlaceOutcome:
        """Create a place using a lifecycle provider, from the fields of its form: `name`,
        and the others as `options`. A refusal of the service behind it, such as a limit of
        machines, has its reason and the provider's figures in the error's data."""
        item = contributions.of(LIFECYCLE_PROVIDERS).get(params.provider)
        if item is None:
            raise RpcError(
                INVALID_PARAMS, "Unknown lifecycle provider", {"provider": params.provider}
            )
        with lifecycle_errors():
            description = MachineDescription(name=params.name, options=params.options)
            return outcome_of(await item.implementation.create(description))


def declare(
    kernel: Namespace, contributions: Contributions, sessions: "Sessions", live: Callable[[], bool]
) -> None:
    """Declare the places' methods and events; `live()` tells whether the plugins have
    started, before which the places they give are not news: the first listing has them."""
    declare_folders(kernel, sessions.sources)
    declare_run(kernel, sessions)
    session_files.declare(kernel, sessions)
    kernel.topic("places.phase.changed", PlacePhase, "A machine appeared or changed phase.")
    kernel.topic(
        "places.changed",
        PlaceID,
        "A place was added or withdrawn, or found reachable or unreachable; "
        "kernel.places.list reads it again.",
    )

    def added_or_withdrawn(id: str) -> None:
        if live():
            sessions.publish(PLACES_CHANGED, PlaceID(id=id))

    contributions.listen(PLACES, added_or_withdrawn)
    declare_making(kernel, contributions, sessions)

    def managed(params: PlaceID) -> ManagedPlace:
        place = sessions.sources.place(params.id)
        if not isinstance(place, ManagedPlace):
            raise refused("this place has no machine lifecycle", place=params.id)
        return place

    @kernel.method("places.phase")
    async def phase(params: PlaceID) -> PlacePhase:
        """Read a machine's lifecycle phase without connecting to it."""
        return phase_of(managed(params))

    @kernel.method("places.start", finish_on_disconnect=True)
    async def start(params: PlaceID) -> PlacePhase:
        """Request that a machine start. The SSH connection may take longer."""
        await change(sessions, place := managed(params), "start", end=False)
        return phase_of(place)

    @kernel.method("places.stop", finish_on_disconnect=True)
    async def stop(params: PlaceID) -> PlacePhase:
        """Request that a machine stop, keeping its sessions for explicit resumption."""
        await change(sessions, place := managed(params), "stop", end=False)
        return phase_of(place)

    @kernel.method("places.delete", finish_on_disconnect=True)
    async def delete(params: DeletePlace) -> PlaceOutcome:
        """Request deletion of a machine, or forget a place without one that Qoqpit added,
        ending active sessions only if requested. The kernel's own computer and a place
        Qoqpit did not make are refused."""
        place = sessions.sources.place(params.id)
        await change(sessions, place, "delete", end=params.end_sessions)
        return outcome_of(place)


def state_changed(sessions: "Sessions", id: str, state: PlaceState, *, live: bool) -> None:
    """A place reported whether it can be reached; told as a change of the places only once
    the plugins have started."""
    sessions.sources.place_states[id] = state, now()
    sessions.resumes.forget(id)
    for record in sessions.records.values():
        if record.place == id and record.ended is None and record.side is None:
            sessions.publish("kernel.sessions.changed", sessions.info(record.id))
    if live:
        sessions.publish(PLACES_CHANGED, PlaceID(id=id))


def phase_changed(sessions: "Sessions", place: ManagedPlace) -> None:
    if place.machine.phase in OFFLINE:
        for record in sessions.records.values():
            if record.place == place.id and record.ended is None:
                if (live := sessions.live.pop(record.id, None)) is not None:
                    live.scope.cancel()
                sessions.stopped.add(record.id)
    elif place.machine.phase == "running":
        sessions.resumes.place_started(place.id)
    for record in sessions.records.values():
        if record.place == place.id and record.ended is None and record.side is None:
            sessions.publish("kernel.sessions.changed", sessions.info(record.id))

"""The public place lifecycle and the coordination with sessions."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from qoqpit.kernel import session_files
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, ApiModel, Namespace, NoParams, RpcError
from qoqpit.kernel.folders import declare_folders
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.place_lifecycle import (
    LIFECYCLE_PROVIDERS,
    OFFLINE,
    Action,
    LifecycleError,
    MachineDescription,
    MachineState,
    ManagedPlace,
    ProviderInfo,
)
from qoqpit.kernel.session_records import refused

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

PHASE_CHANGED = "kernel.places.phase.changed"


class PlaceID(ApiModel):
    id: str


class PlacePhase(PlaceID):
    name: str
    machine: MachineState


class CreatePlace(MachineDescription):
    provider: str


class DeletePlace(PlaceID):
    end_sessions: bool = False


class Providers(ApiModel):
    providers: list[ProviderInfo]


def phase_of(place: ManagedPlace) -> PlacePhase:
    return PlacePhase(id=place.id, name=place.name, machine=place.machine)


@contextmanager
def lifecycle_errors() -> Iterator[None]:
    try:
        yield
    except LifecycleError as error:
        raise RpcError(
            REFUSED, "Place lifecycle refused", {"reason": str(error), **error.details}
        ) from None


async def change(
    sessions: "Sessions", place: ManagedPlace, action: Action, *, end: bool
) -> PlacePhase:
    if action != "start" and place.machine.protected:
        raise refused("this machine may be running the kernel", place=place.id)
    if place.id in sessions.sources.changing:
        raise refused("a lifecycle operation is already in progress", place=place.id)
    records = [
        record
        for record in sessions.records.values()
        if record.place == place.id and record.ended is None
    ]
    if any(record.id in sessions.starting or record.id in sessions.ending for record in records):
        raise refused("a session is starting or ending on this place", place=place.id)
    sessions.sources.changing.add(place.id)
    try:
        if action == "delete" and place.machine.phase not in (*OFFLINE, "deleting"):
            pending = [record for record in records if record.id not in sessions.stopped]
            if pending and not end:
                raise refused("sessions may still be running on this place", place=place.id)
            for record in pending:
                await sessions.end(record.id)
        with lifecycle_errors():
            await place.change(action)
        return phase_of(place)
    finally:
        sessions.sources.changing.remove(place.id)


def declare(kernel: Namespace, contributions: Contributions, sessions: "Sessions") -> None:
    declare_folders(kernel, sessions.sources)
    session_files.declare(kernel, sessions)
    kernel.topic("places.phase.changed", PlacePhase, "A machine appeared or changed phase.")

    def managed(params: PlaceID) -> ManagedPlace:
        place = sessions.sources.place(params.id)
        if not isinstance(place, ManagedPlace):
            raise refused("this place has no machine lifecycle", place=params.id)
        return place

    @kernel.method("places.providers")
    async def providers(_params: NoParams) -> Providers:
        """The configured lifecycle providers and the accounts they act as."""
        return Providers(
            providers=[
                item.implementation.info
                for _, item in sorted(contributions.of(LIFECYCLE_PROVIDERS).items())
            ]
        )

    @kernel.method("places.create", finish_on_disconnect=True)
    async def create(params: CreatePlace) -> PlacePhase:
        """Create a machine using a lifecycle provider."""
        item = contributions.of(LIFECYCLE_PROVIDERS).get(params.provider)
        if item is None:
            raise RpcError(
                INVALID_PARAMS, "Unknown lifecycle provider", {"provider": params.provider}
            )
        with lifecycle_errors():
            description = MachineDescription(name=params.name, options=params.options)
            return phase_of(await item.implementation.create(description))

    @kernel.method("places.phase")
    async def phase(params: PlaceID) -> PlacePhase:
        """Read a machine's lifecycle phase without connecting to it."""
        return phase_of(managed(params))

    @kernel.method("places.start", finish_on_disconnect=True)
    async def start(params: PlaceID) -> PlacePhase:
        """Request that a machine start. The SSH connection may take longer."""
        return await change(sessions, managed(params), "start", end=False)

    @kernel.method("places.stop", finish_on_disconnect=True)
    async def stop(params: PlaceID) -> PlacePhase:
        """Request that a machine stop, keeping its sessions for explicit resumption."""
        return await change(sessions, managed(params), "stop", end=False)

    @kernel.method("places.delete", finish_on_disconnect=True)
    async def delete(params: DeletePlace) -> PlacePhase:
        """Request deletion of a machine, ending active sessions only if requested."""
        return await change(sessions, managed(params), "delete", end=params.end_sessions)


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
        if record.place == place.id and record.ended is None:
            sessions.publish("kernel.sessions.changed", sessions.info(record.id))

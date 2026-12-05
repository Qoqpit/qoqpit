"""Contract coverage and an in-memory implementation of the optional lifecycle."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import anyio
import pytest

from qoqpit.kernel.place_lifecycle import (
    Action,
    LifecycleError,
    LifecycleProvider,
    MachineDescription,
    MachineState,
    ManagedPlace,
    Phase,
    ProviderInfo,
)
from qoqpit.kernel.places import PlaceState, PlaceUnreachableError
from qoqpit.testing.places import FakePlace


class FakeManagedPlace(FakePlace):
    def __init__(self, id: str, name: str, changed: Callable[[ManagedPlace], None]) -> None:
        super().__init__(id, name)
        self.machine = MachineState(phase="starting", since=datetime.now(UTC), protected=False)
        self.reachable = PlaceState(reachable=False, reason="the machine is starting")
        self.changed = changed

    async def settle(self, phase: Phase) -> None:
        if self.machine.phase != phase:
            self.machine = self.machine.model_copy(
                update={"phase": phase, "since": datetime.now(UTC)}
            )
            if phase == "stopped":
                for terminal in self.terminals_by_name.values():
                    for watcher in terminal.watchers:
                        watcher.put_nowait(b"")
                self.terminals_by_name.clear()
            self.reachable = PlaceState(
                reachable=phase == "running", reason=None if phase == "running" else phase
            )
            self.changed(self)

    async def change(self, action: Action) -> None:
        if self.machine.phase == "gone":
            raise LifecycleError("the machine is gone")
        phase: dict[Action, Phase] = {"start": "starting", "stop": "stopping", "delete": "deleting"}
        await self.settle(phase[action])


class FakeLifecycleProvider:
    id = "fake-provider"
    info = ProviderInfo(id=id, name="Fake", account="Test")

    def __init__(self, register: Callable[[ManagedPlace], None]) -> None:
        self.register = register
        self.places: list[FakeManagedPlace] = []

    async def create(self, description: MachineDescription) -> FakeManagedPlace:
        place = FakeManagedPlace(f"fake-{len(self.places) + 1}", description.name, lambda _: None)
        self.places.append(place)
        self.register(place)
        return place


def phase_of(place: ManagedPlace) -> Phase:
    return place.machine.phase


@pytest.mark.anyio
class LifecycleContract:
    @pytest.fixture
    def lifecycle(self) -> LifecycleProvider:
        raise NotImplementedError

    @pytest.fixture
    def settle(self) -> Callable[[ManagedPlace, Phase], Awaitable[None]]:
        """Let the provider reach a phase, driving the test stand-in if needed."""
        raise NotImplementedError

    async def test_machine_lifecycle(
        self, lifecycle: LifecycleProvider, settle: Callable[[ManagedPlace, Phase], Awaitable[None]]
    ) -> None:
        assert isinstance(lifecycle, LifecycleProvider)
        place = await lifecycle.create(MachineDescription(name="Disposable"))
        assert isinstance(place, ManagedPlace)
        assert place.name == "Disposable"
        id = place.id
        assert phase_of(place) == "starting"
        first = place.machine.since
        await settle(place, "running")
        assert phase_of(place) == "running"
        assert place.machine.since >= first
        with anyio.fail_after(10):
            while not (await place.state()).reachable:  # noqa: ASYNC110 polls SSH readiness
                await anyio.sleep(0.1)
        await place.change("stop")
        assert phase_of(place) == "stopping"
        await settle(place, "stopped")
        stopped = place.machine
        assert stopped.phase == "stopped"
        assert not (await place.state()).reachable
        with pytest.raises(PlaceUnreachableError):
            await place.terminals()
        assert place.machine == stopped
        await place.change("start")
        assert phase_of(place) == "starting"
        await settle(place, "running")
        await place.change("delete")
        assert phase_of(place) == "deleting"
        await settle(place, "gone")
        assert phase_of(place) == "gone"
        assert place.id == id
        assert not (await place.state()).reachable

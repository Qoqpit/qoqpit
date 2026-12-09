from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.place_lifecycle import (
    LIFECYCLE_PROVIDERS,
    LifecycleProvider,
    MachineDescription,
    ManagedPlace,
    Phase,
)
from qoqpit.testing.place_lifecycle import (
    FakeLifecycleProvider,
    FakeManagedPlace,
    FormContract,
    LifecycleContract,
)
from tests.ona_place import OnaStandIn, configured
from tests.ssh_place import Computer, computer


class TestFakeLifecycle(LifecycleContract, FormContract):
    @pytest.fixture
    def lifecycle(self) -> LifecycleProvider:
        return FakeLifecycleProvider(lambda _: None)

    @pytest.fixture
    def description(self) -> MachineDescription:
        return MachineDescription(name="Disposable", options={"size": "large"})

    @pytest.fixture
    def settle(self) -> Callable[[ManagedPlace, Phase], Awaitable[None]]:
        async def transition(place: ManagedPlace, phase: Phase) -> None:
            assert isinstance(place, FakeManagedPlace)
            await place.settle(phase)

        return transition


class TestOnaLifecycle(LifecycleContract, FormContract):
    @pytest.fixture
    def remote(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
        with computer(tmp_path, monkeypatch) as machine:
            yield machine

    @pytest.fixture
    async def ona(
        self, tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
    ) -> AsyncIterator[OnaStandIn]:
        async with configured(tmp_path / "ona", remote, monkeypatch) as instance:
            yield instance

    @pytest.fixture
    def lifecycle(self, ona: OnaStandIn) -> LifecycleProvider:
        return ona.provider

    @pytest.fixture
    def description(self) -> MachineDescription:
        return MachineDescription(name="Disposable", options={"source": "", "classId": "small"})

    @pytest.fixture
    def settle(self, ona: OnaStandIn) -> Callable[[ManagedPlace, Phase], Awaitable[None]]:
        async def transition(place: ManagedPlace, phase: Phase) -> None:
            if phase == "gone":
                ona.change(visible=False)
                await ona.refresh()
                with anyio.fail_after(15):
                    while place.machine.phase != "gone":  # noqa: ASYNC110 verifies delete confirmation
                        await anyio.sleep(0.02)
            else:
                ona.change(visible=True, phase=phase.upper())
                await ona.refresh()

        return transition


@pytest.fixture
async def kernel(tmp_path: Path) -> AsyncIterator[Kernel]:
    kernel = Kernel(tmp_path / "data")
    async with kernel.running():
        yield kernel


class TestSshPlaces(FormContract):
    @pytest.fixture
    def lifecycle(self, kernel: Kernel) -> LifecycleProvider:
        return kernel.contributions.of(LIFECYCLE_PROVIDERS)["ssh-place"].implementation

    @pytest.fixture
    def description(self) -> MachineDescription:
        return MachineDescription(name="Build box", options={"address": "build@stand-in:2222"})


class TestContainerPlaces(FormContract):
    @pytest.fixture
    def lifecycle(self, kernel: Kernel) -> LifecycleProvider:
        return kernel.contributions.of(LIFECYCLE_PROVIDERS)["container-place"].implementation

    @pytest.fixture
    def description(self) -> MachineDescription:
        return MachineDescription(name="Python sessions", options={"image": "localhost/python:3"})

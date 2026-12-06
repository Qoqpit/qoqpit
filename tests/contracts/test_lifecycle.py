from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.place_lifecycle import LifecycleProvider, ManagedPlace, Phase
from qoqpit.testing.place_lifecycle import (
    FakeLifecycleProvider,
    FakeManagedPlace,
    LifecycleContract,
)
from tests.ona_place import OnaStandIn, configured
from tests.ssh_place import Computer, computer


class TestFakeLifecycle(LifecycleContract):
    @pytest.fixture
    def lifecycle(self) -> LifecycleProvider:
        return FakeLifecycleProvider(lambda _: None)

    @pytest.fixture
    def settle(self) -> Callable[[ManagedPlace, Phase], Awaitable[None]]:
        async def transition(place: ManagedPlace, phase: Phase) -> None:
            assert isinstance(place, FakeManagedPlace)
            await place.settle(phase)

        return transition


class TestOnaLifecycle(LifecycleContract):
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

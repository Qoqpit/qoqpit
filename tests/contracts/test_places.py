"""Every place of work runs the same contract suite."""

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from qoqpit.kernel.place_lifecycle import MachineDescription
from qoqpit.kernel.places import Place
from qoqpit.testing.places import FakeFiles, FakePlace, PlaceContract, PlaceFiles
from tests.ona_place import configured
from tests.places import LocalFiles, kernel_place, own_tmux
from tests.ssh_place import Computer, computer, connected


class TestFakePlace(PlaceContract):
    @pytest.fixture
    def fake(self) -> FakePlace:
        return FakePlace()

    @pytest.fixture
    def place(self, fake: FakePlace) -> Place:
        return fake

    @pytest.fixture
    def files(self, fake: FakePlace) -> PlaceFiles:
        return FakeFiles(fake)


class TestLocalPlace(PlaceContract):
    @pytest.fixture
    async def place(self, tmp_path: Path) -> AsyncIterator[Place]:
        with own_tmux(tmp_path / "data"):
            async with kernel_place(tmp_path / "data") as place:
                yield place

    @pytest.fixture
    def files(self, tmp_path: Path) -> PlaceFiles:
        (tmp_path / "files").mkdir()
        return LocalFiles(tmp_path / "files")


class TestSshPlace(PlaceContract):
    @pytest.fixture
    def remote(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
        with computer(tmp_path, monkeypatch) as machine:
            yield machine

    @pytest.fixture
    async def place(self, tmp_path: Path, remote: Computer) -> AsyncIterator[Place]:
        async with connected(tmp_path / "kernel", remote) as (_, place):
            assert (await place.state()).reachable, remote.log.read_text()
            yield place

    @pytest.fixture
    def files(self, remote: Computer) -> PlaceFiles:
        return LocalFiles(remote.home)


class TestOnaPlace(PlaceContract):
    @pytest.fixture
    def remote(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
        with computer(tmp_path, monkeypatch) as machine:
            yield machine

    @pytest.fixture
    async def place(
        self, tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
    ) -> AsyncIterator[Place]:
        async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
            await ona.provider.create(MachineDescription(name="Disposable"))
            ona.change(visible=True, phase="RUNNING")
            await ona.refresh()
            place = ona.place()
            assert (await place.state()).reachable, remote.log.read_text()
            yield place

    @pytest.fixture
    def files(self, remote: Computer) -> PlaceFiles:
        return LocalFiles(remote.home)

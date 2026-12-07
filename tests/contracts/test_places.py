"""Every place of work runs the same contract suite."""

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.container_worker import ContainerWorker
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.place_lifecycle import MachineDescription
from qoqpit.kernel.places import PLACES, Place, PlaceState
from qoqpit.kernel.plugins import BUILT_IN, Plugins
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakeFiles, FakePlace, PlaceContract, PlaceFiles
from tests.container_fixture import new_repo, resources, run_podman
from tests.ona_place import configured
from tests.places import LocalFiles, kernel_place, own_tmux
from tests.ssh_place import Computer, computer, connected

podman = pytest.fixture(run_podman, name="podman")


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


class TestContainerPlace(PlaceContract):
    @pytest.fixture
    async def container_session(
        self, tmp_path: Path, podman: Path
    ) -> AsyncIterator[ContainerWorker]:
        kernel = Kernel(tmp_path / "data")
        kernel.plugins = Plugins(kernel, [(BUILT_IN, True)], only={"container-place"})
        # The contract starts its own terminals in the session's container.
        kernel.contributions.add(HARNESSES, "test", FakeHarness())
        repo = new_repo(tmp_path)
        async with kernel.running():
            place = kernel.contributions.of(PLACES)["container"].implementation
            assert isinstance(place, ContainerPlace)
            assert await place.state() == PlaceState(reachable=True)
            session = await kernel.call(
                "kernel.sessions.create",
                {
                    "harness": "fake",
                    "place": place.id,
                    "folder": str(repo),
                    "workspace": "worktree",
                },
            )
            key = {"id": session["id"]}
            try:
                worker = kernel.sessions.live[session["id"]].place
                assert isinstance(worker, ContainerWorker)
                assert session["terminal"] is None
                yield worker
            finally:
                await kernel.call("kernel.sessions.end", key)
        assert not resources(podman, "container")
        assert not resources(podman, "network")

    @pytest.fixture
    def place(self, container_session: ContainerWorker) -> Place:
        return container_session

    @pytest.fixture
    def files(self, container_session: ContainerWorker) -> PlaceFiles:
        return LocalFiles(Path(container_session.folder))

"""Every place of work runs the same contract suite."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from qoqpit.kernel.places import Place
from qoqpit.testing.places import FakeFiles, FakePlace, PlaceContract, PlaceFiles
from tests.places import LocalFiles, local_place, own_tmux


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
    def place(self, tmp_path: Path) -> Iterator[Place]:
        with own_tmux(tmp_path / "data"):
            yield local_place(tmp_path / "data")

    @pytest.fixture
    def files(self, tmp_path: Path) -> PlaceFiles:
        (tmp_path / "files").mkdir()
        return LocalFiles(tmp_path / "files")

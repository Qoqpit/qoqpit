"""The shared copy contract runs against memory and a private Git repository on disk."""

from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.copy_destinations import COPY_DESTINATIONS, CopyDestination
from qoqpit.testing.copy_destinations import CopyDestinationContract, FakeCopies
from tests.copy_support import copy_kernel, repository


class TestFakeCopies(CopyDestinationContract):
    @pytest.fixture
    def destination(self) -> CopyDestination:
        return FakeCopies(lambda: "memory")


class TestGitCopies(CopyDestinationContract):
    @pytest.fixture
    def destination(self, tmp_path: Path) -> CopyDestination:
        kernel = copy_kernel(tmp_path, tmp_path / "data")

        async def open_destination() -> CopyDestination:
            remote = await repository(tmp_path)
            await kernel.start()
            await kernel.call(
                "kernel.settings.set", {"key": "git-copy.repository", "value": str(remote)}
            )
            return kernel.contributions.of(COPY_DESTINATIONS)["git"].implementation

        return anyio.run(open_destination)

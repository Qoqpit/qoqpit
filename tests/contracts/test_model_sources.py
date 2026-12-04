"""Every model source runs the same contract suite: the fake, the built-in own login and
the endpoint with a key."""

from collections.abc import Iterator
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.model_sources import MODEL_SOURCES, ModelSource, OwnLogin
from qoqpit.kernel.places import PLACES
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.model_sources import FakeModelSource, ModelSourceContract
from qoqpit.testing.places import FakePlace
from tests.model_sources import answering_endpoint, configure_endpoint
from tests.plugin_folders import write_guide_examples


class TestFakeModelSource(ModelSourceContract):
    @pytest.fixture
    def source(self) -> ModelSource:
        return FakeModelSource()


class TestOwnLogin(ModelSourceContract):
    @pytest.fixture
    def source(self) -> ModelSource:
        return OwnLogin()


class TestEndpointSource(ModelSourceContract):
    @pytest.fixture
    def place(self) -> str:
        return "local"

    @pytest.fixture
    def endpoint(self) -> Iterator[str]:
        with answering_endpoint() as address:
            yield address

    @pytest.fixture
    def kernel(self, tmp_path: Path, endpoint: str) -> Kernel:
        kernel = Kernel(tmp_path)

        async def set_up() -> None:
            await kernel.start()
            await kernel.call("kernel.plugins.disable", {"id": "local-place"})
            await configure_endpoint(kernel, endpoint)

        anyio.run(set_up)
        kernel.contributions.add(HARNESSES, "contract", FakeHarness())
        kernel.contributions.add(PLACES, "contract", FakePlace("local"))
        return kernel

    @pytest.fixture
    def source(self, kernel: Kernel) -> ModelSource:
        return kernel.contributions.of(MODEL_SOURCES)["endpoint"].implementation


class TestTheGuidesModelSource(ModelSourceContract):
    """A real implementation made by following only docs/plugins.md."""

    @pytest.fixture
    def served(self) -> str:
        return "log-agent"

    @pytest.fixture
    def kernel(self, tmp_path: Path) -> Kernel:
        write_guide_examples(tmp_path / "plugins")
        kernel = Kernel(tmp_path)
        anyio.run(kernel.start)
        kernel.contributions.add(HARNESSES, "contract", FakeHarness("log-agent"))
        kernel.contributions.add(PLACES, "contract", FakePlace())
        return kernel

    @pytest.fixture
    def source(self, kernel: Kernel) -> ModelSource:
        return kernel.contributions.of(MODEL_SOURCES)["home-model"].implementation

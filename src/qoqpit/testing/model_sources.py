"""The contract tests every model source passes, and a fake model source.

An implementation runs the suite by naming itself in a subclass, set up so that it
serves the suite's fake harness, `fake` unless the subclass names another id in
`served`, and can be used in the suite's place:

    class TestMySource(ModelSourceContract):
        @pytest.fixture
        def source(self) -> ModelSource:
            return MySource()

A source that lives in a plugin and reads its settings from its kernel names that
kernel too, in the `kernel` fixture, with the fake harness and a fake place in it. The
suite knows only the contract and the kernel's public API.
"""

import json
import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from qoqpit.kernel.agent_kinds import ID
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Harness, Model, SourceLaunch
from qoqpit.kernel.model_sources import MODEL_SOURCES, ModelSource, SourceCheck
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.prices import Rates
from qoqpit.kernel.session_records import SESSIONS_FILE
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace

HARNESS = "fake"


@dataclass
class FakeModelSource:
    """A source with an address, a key and its own models, for the fake harness. Give
    it a `reason` to make its check fail."""

    id: str = "fake-source"
    name: str = "Fake source"
    harnesses: Collection[str] = (HARNESS,)
    given: Sequence[Model] = (Model("gateway-small", "Gateway small"),)
    address: str = "http://127.0.0.1:9/fake"
    key: str = "fake-source-secret"
    options: Sequence[str] = ("--fake-source",)
    files: Mapping[str, bytes] = field(default_factory=dict)
    reason: str | None = None
    rates: Rates = field(
        default_factory=lambda: Rates(fresh_input=1, cache_write=1, cache_read=0.1, output=5)
    )

    def serves(self, harness: str) -> bool:
        return harness in self.harnesses

    async def models(self, harness: Harness) -> Sequence[Model]:  # noqa: ARG002 - the same models for every harness
        return self.given

    async def check(self, harness: str, place: str) -> SourceCheck:  # noqa: ARG002 - usable everywhere unless told otherwise
        return SourceCheck(usable=self.reason is None, reason=self.reason)

    async def launch(self, harness: str, model: str | None) -> SourceLaunch | None:  # noqa: ARG002 - the same launch for every harness
        environment = {"FAKE_SOURCE_ADDRESS": self.address, "FAKE_SOURCE_MODEL": model or ""}
        return SourceLaunch(environment, {"FAKE_SOURCE_KEY": self.key}, self.options, self.files)

    def prices(self, harness: str) -> Mapping[str, Rates]:  # noqa: ARG002 - the same prices for every harness
        return {model.id: self.rates for model in self.given}


class ModelSourceContract:
    @pytest.fixture
    def source(self) -> ModelSource:
        raise NotImplementedError("a subclass names the implementation in this fixture")

    @pytest.fixture
    def served(self) -> str:
        """The id of a harness the source serves; the suite's fake harness takes it."""
        return HARNESS

    @pytest.fixture
    def place(self) -> str:
        """The id of the place the suite's sessions run in."""
        return "fake"

    @pytest.fixture
    def kernel(self, source: ModelSource, served: str, place: str, tmp_path: Path) -> Kernel:
        kernel = Kernel(tmp_path)
        if source.id not in kernel.contributions.of(MODEL_SOURCES):
            kernel.contributions.add(MODEL_SOURCES, "contract", source)
        kernel.contributions.add(HARNESSES, "contract", FakeHarness(served))
        kernel.contributions.add(PLACES, "contract", FakePlace(place))
        return kernel

    @pytest.fixture
    def harness(self, kernel: Kernel, served: str) -> Harness:
        return kernel.contributions.of(HARNESSES)[served].implementation

    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"

    def test_follows_the_protocol(self, source: ModelSource) -> None:
        assert isinstance(source, ModelSource)

    def test_its_id_and_name(self, source: ModelSource) -> None:
        assert ID.fullmatch(source.id)
        assert source.name.strip()
        assert "\n" not in source.name

    def test_it_serves_its_harness(self, source: ModelSource, served: str) -> None:
        assert source.serves(served)
        assert isinstance(source.serves("no-such-harness"), bool)

    @pytest.mark.anyio
    async def test_its_models_have_distinct_ids_and_one_line_names(
        self, source: ModelSource, harness: Harness
    ) -> None:
        models = await source.models(harness)

        assert len({model.id for model in models}) == len(models)
        assert all(model.id and model.name.strip() and "\n" not in model.name for model in models)

    @pytest.mark.anyio
    async def test_its_check_gives_a_reason_exactly_when_it_cannot_be_used(
        self, source: ModelSource, served: str, place: str
    ) -> None:
        check = await source.check(served, place)

        assert isinstance(check, SourceCheck)
        assert check.usable == (check.reason is None)

    @pytest.mark.anyio
    async def test_a_launch_keeps_its_secrets_apart(
        self, source: ModelSource, harness: Harness, served: str
    ) -> None:
        for model in [None, *(model.id for model in await source.models(harness))]:
            needs = await source.launch(served, model)
            if needs is None:
                continue
            assert not needs.environment.keys() & needs.secrets.keys()
            options = " ".join(needs.options)
            assert not [value for value in needs.secrets.values() if value in options]

    @pytest.mark.anyio
    async def test_its_prices_are_for_its_models_and_not_negative(
        self, source: ModelSource, harness: Harness, served: str
    ) -> None:
        prices = source.prices(served)
        models = {model.id for model in await source.models(harness)}

        assert prices.keys() <= models
        assert all(
            min(p.fresh_input, p.output, p.cache_write, p.cache_read) >= 0 for p in prices.values()
        )

    @pytest.mark.anyio
    async def test_the_public_api_lists_it_for_the_harness_with_its_check(
        self, source: ModelSource, kernel: Kernel, harness: Harness, place: str
    ) -> None:
        served = harness.id
        listed = await kernel.call("kernel.modelSources.list", {"harness": served, "place": place})

        check = await source.check(served, place)
        mine = next(entry for entry in listed["sources"] if entry["id"] == source.id)
        models = [{"id": m.id, "name": m.name} for m in await source.models(harness)]
        assert (mine["usable"], mine["reason"], mine["models"]) == (
            check.usable,
            check.reason,
            models,
        )

    @pytest.mark.anyio
    async def test_a_session_with_it_records_it_and_shows_no_secret(
        self,
        source: ModelSource,
        kernel: Kernel,
        harness: Harness,
        place: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.DEBUG)
        served = harness.id
        params = {"harness": served, "place": place, "folder": "/work", "source": source.id}
        assert (await source.check(served, place)).usable, "the suite needs a usable source"
        needs = await source.launch(served, None)
        secrets = [] if needs is None else [value for value in needs.secrets.values() if value]

        async with kernel.running():
            session = await kernel.call("kernel.sessions.create", params)
            listed = await kernel.call("kernel.sessions.list")
            launch = kernel.sessions.records[session["id"]].launch

        assert (session["source"], session["model"]) == (source.id, None)
        assert launch is not None
        if needs is not None:
            assert needs.environment.keys() <= launch.environment.keys()
            assert not needs.secrets.keys() & launch.environment.keys()
        assert kernel.data is not None
        shown = json.dumps([session, listed]) + (kernel.data / SESSIONS_FILE).read_text()
        shown += caplog.text
        assert not [secret for secret in secrets if secret in shown]

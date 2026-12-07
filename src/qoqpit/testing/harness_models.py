"""The shared checks for a harness that reads its own login's models on each computer and
account (`Capabilities.model_reader`), rather than declaring them."""

from collections.abc import Sequence

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Harness, LaunchRequest, ModelReader
from qoqpit.kernel.places import PLACES, CommandResult
from qoqpit.testing.places import FakePlace


class ReadingPlace(FakePlace):
    """A place where the reader's command prints `answer`."""

    def __init__(self, reader: ModelReader, answer: bytes) -> None:
        super().__init__("reading")
        self.reader, self.answer = reader, answer

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if tuple(command) == tuple(self.reader.command):
            self.runs.append((tuple(command), folder))
            return CommandResult(0, self.answer, b"", timed_out=False)
        return await super().run(command, time_limit, folder)


class HarnessModelsContract:
    @pytest.fixture
    def models_read(self) -> bytes:
        """For a harness with a model reader: what its command prints for a computer and
        account that offer models, as the harness's program gives it."""
        return b""

    def reader(self, harness: Harness) -> ModelReader:
        reader = harness.capabilities.model_reader
        if reader is None:
            pytest.skip("this harness declares its models")
        return reader

    def test_its_model_reader_reads_models_and_explains_an_answer_it_cannot_read(
        self, harness: Harness, models_read: bytes
    ) -> None:
        reader = self.reader(harness)
        models = reader.models(models_read)

        assert reader.command
        assert reader.time_limit > 0
        assert models
        assert len({model.id for model in models}) == len(models)
        assert all(model.name.strip() and "\n" not in model.name for model in models)
        with pytest.raises(ValueError, match=r"^[^\n]+$"):
            reader.models(b"\x00 no models here")

    @pytest.mark.anyio
    async def test_a_launch_takes_each_model_its_reader_reads(
        self, harness: Harness, models_read: bytes
    ) -> None:
        reader = self.reader(harness)
        place = FakePlace()
        for model in reader.models(models_read):
            launch = await harness.launch(LaunchRequest("s1", "/work", model.id), place)
            assert model.id in launch.command

    @pytest.mark.anyio
    async def test_the_public_api_offers_the_models_read_in_the_place(
        self, harness: Harness, models_read: bytes
    ) -> None:
        reader = self.reader(harness)
        place = ReadingPlace(reader, models_read)
        kernel = Kernel()
        kernel.contributions.add(HARNESSES, "contract", harness)
        kernel.contributions.add(PLACES, "contract", place)
        async with kernel.running():
            listed = await kernel.call(
                "kernel.modelSources.list", {"harness": harness.id, "place": place.id}
            )

        own = next(source for source in listed["sources"] if source["id"] == "own")
        models = [{"id": model.id, "name": model.name} for model in reader.models(models_read)]
        assert (own["models"], "modelsReason" in own) == (models, False)
        assert [folder for _, folder in place.runs] == [f"{place.LAUNCHES}/models-{harness.id}"]

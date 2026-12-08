"""The shared checks for a harness that can be asked one short question
(`Capabilities.one_shot`), a fake way of asking one, and a place that answers it."""

import json
from collections.abc import Sequence

import anyio
import pytest

from qoqpit.kernel.harness_questions import INSTRUCTIONS, QUESTION, Question, ask
from qoqpit.kernel.harnesses import Harness, Usage
from qoqpit.kernel.one_shot import OneShot, OneShotAnswer
from qoqpit.kernel.places import CommandResult
from qoqpit.testing.places import FakePlace


def fake_answer(output: bytes) -> OneShotAnswer:
    """What `fake-one-shot` prints: a JSON object with the answer's `text`, the `model`
    that wrote it and its `cost`."""
    try:
        answer = json.loads(output)
    except ValueError:
        answer = None
    match answer:
        case {"text": str(text)}:
            model = answer.get("model")
            usage = Usage("fake-question", model, fresh_input=50, output=3) if model else None
            cost = answer.get("cost")
            return OneShotAnswer(text, usage, cost if isinstance(cost, float) else None)
        case _:
            raise ValueError("the fake's answer could not be read")


LONGEST_WAIT = 120
"""The most seconds a harness may give its one-shot command."""

FAKE_ONE_SHOT = OneShot(("fake-one-shot",), fake_answer, time_limit=2.0)


def answered(text: str, model: str = "fake-small") -> bytes:
    """What `fake-one-shot` prints for an answer of `text`."""
    return json.dumps({"text": text, "model": model, "cost": 0.0001}).encode()


class AnsweringPlace(FakePlace):
    """A place where a harness's one-shot command, run directly or in PRoot, ends as
    `result` says after `delay` seconds, noting the files it found in its folder."""

    def __init__(
        self, one_shot: OneShot, result: CommandResult, delay: float = 0.0, id: str = "fake"
    ) -> None:
        super().__init__(id)
        self.one_shot, self.result, self.delay = one_shot, result, delay
        self.asked: list[dict[str, bytes]] = []

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        asked = tuple(self.one_shot.command)
        if tuple(command[-len(asked) :]) != asked or folder is None:
            return await super().run(command, time_limit, folder)
        self.runs.append((tuple(command), folder))
        names = (INSTRUCTIONS, QUESTION)
        self.asked.append({name: self.files[f"{folder}/{name}"].data for name in names})
        if self.delay > time_limit:
            await anyio.sleep(time_limit)
            return CommandResult(None, b"", b"", timed_out=True)
        await anyio.sleep(self.delay)
        return self.result


class HarnessQuestionsContract:
    @pytest.fixture
    def question_answered(self) -> bytes:
        """For a harness that can be asked a question: what its command prints for the
        answer `Release planning`, as the harness's program gives it."""
        return b""

    def one_shot(self, harness: Harness) -> OneShot:
        one_shot = harness.capabilities.one_shot
        if one_shot is None:
            pytest.skip("this harness cannot be asked a question")
        return one_shot

    def test_its_one_shot_reads_an_answer_and_explains_one_it_cannot_read(
        self, harness: Harness, question_answered: bytes
    ) -> None:
        one_shot = self.one_shot(harness)

        assert one_shot.command
        assert 0 < one_shot.time_limit <= LONGEST_WAIT
        assert one_shot.answer(question_answered).text.strip() == "Release planning"
        with pytest.raises(ValueError, match=r"^[^\n]+$"):
            one_shot.answer(b"\x00 no answer here")

    @pytest.mark.anyio
    async def test_a_question_is_asked_in_a_private_folder_removed_afterwards(
        self, harness: Harness, question_answered: bytes
    ) -> None:
        one_shot = self.one_shot(harness)
        place = AnsweringPlace(one_shot, CommandResult(0, question_answered, b"", timed_out=False))

        answer = await ask(harness, place, "contract", Question("Name it.", "What is it?"))

        assert answer.text.strip() == "Release planning"
        assert place.asked == [{INSTRUCTIONS: b"Name it.", QUESTION: b"What is it?"}]
        assert [folder for _, folder in place.runs] == [f"{place.LAUNCHES}/contract"]
        assert not [path for path in place.files if path.startswith(f"{place.LAUNCHES}/")]

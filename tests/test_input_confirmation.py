"""Use the writer's file boundary when confirming previously uncertain input."""

import pytest

from qoqpit.kernel.input_confirmation import InputConfirmation, file_boundary
from qoqpit.kernel.places import PlaceState
from qoqpit.testing.places import FakePlace

pytestmark = pytest.mark.anyio


async def test_an_explicitly_missing_file_differs_from_an_unreachable_place() -> None:
    place = FakePlace()
    path = "/work/transcript.jsonl"
    missing = await file_boundary(place, path, 1)
    assert missing is not None
    assert missing.path == path
    assert missing.size == 0
    assert missing.identity is None

    place.reachable = PlaceState(reachable=False, reason="disconnected")
    assert await file_boundary(place, path, 1) is None


async def test_a_replacement_with_the_same_path_cannot_confirm_input() -> None:
    place, path = FakePlace(), "/work/transcript.jsonl"
    original = b'{"person": "initial"}\n'
    replacement = b'{"person": "expected"}\n'
    place.write_file(path, original)
    input_ = InputConfirmation()
    input_.read(path, original)
    assert await input_.begin(place, path, "expected", 1)
    place.replace_file(path, original + replacement)
    input_.read(path, replacement)
    input_.observe("expected")
    assert not await input_.confirmed(place, 1)


async def test_a_matching_record_from_another_transcript_does_not_confirm_input() -> None:
    place = FakePlace()
    original, other = "/work/transcript.jsonl", "/work/unrelated.jsonl"
    input_ = InputConfirmation()
    assert await input_.begin(place, original, "expected", 1)
    record = b'{"person": "expected"}\n'
    place.write_file(other, record)
    input_.read(other, record)
    input_.observe("expected")
    assert not await input_.confirmed(place, 1)

    place.write_file(original, record)
    input_.read(original, record)
    input_.observe("expected")
    assert await input_.confirmed(place, 1)

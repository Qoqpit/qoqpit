"""A container place that cannot work on this computer, with a Podman stand-in for each
reason: the place says why in plain words from Podman's own answer, once, as unavailable on
this computer rather than out of reach, without a problem by Settings, and without asking
Podman more often than once per listing."""

import os
from pathlib import Path

import pytest

from qoqpit.kernel import container_place, podman_runtime
from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.places import PlaceState
from qoqpit.kernel.podman_runtime import (
    AS_ROOT,
    DEFAULT_IMAGE,
    INSTALL_PODMAN,
    NO_USER_NAMESPACES,
    NOT_ANSWERING,
    NOT_STARTING,
)
from qoqpit.testing.fake_harness import FakeHarness
from tests.podman_answers import info_calls, podman_answering
from tests.test_sessions_local import running

IMAGE_MISSING = (
    f"The session image {DEFAULT_IMAGE} is not installed in Podman on this computer. Build it "
    "with `podman build -t localhost/qoqpit-session:latest -f Containerfile .`."
)
REASONS = [
    ("namespaces", NO_USER_NAMESPACES),
    ("root", AS_ROOT),
    ("image", IMAGE_MISSING),
    ("silent", NOT_ANSWERING),
    ("broken", NOT_STARTING),
]


@pytest.fixture
def podman(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "podman"
    podman_answering(folder, "rootless")
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(container_place, "STATE_TIME", 3)
    return folder


@pytest.mark.anyio
@pytest.mark.parametrize(("answer", "words"), REASONS)
async def test_each_reason_is_said_in_plain_words_as_unavailable_here(
    tmp_path: Path, podman: Path, answer: str, words: str
) -> None:
    (podman / "answer").write_text(answer)
    place = ContainerPlace(tmp_path / "data", lambda: DEFAULT_IMAGE)

    state = await place.state()

    assert state == PlaceState(reachable=False, reason=words, unavailable=True)


@pytest.mark.anyio
async def test_podman_that_is_not_installed_is_said_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", os.fspath(tmp_path))
    place = ContainerPlace(tmp_path / "data", lambda: DEFAULT_IMAGE)

    assert await place.state() == PlaceState(
        reachable=False, reason=INSTALL_PODMAN, unavailable=True
    )


@pytest.mark.anyio
async def test_a_podman_call_that_does_not_end_is_not_answering(
    tmp_path: Path, podman: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (podman / "answer").write_text("silent")
    monkeypatch.setattr(container_place, "STATE_TIME", 30)
    monkeypatch.setattr(podman_runtime, "COMMAND_TIME", 0.5)
    place = ContainerPlace(tmp_path / "data", lambda: DEFAULT_IMAGE)

    assert await place.state() == PlaceState(
        reachable=False, reason=NOT_ANSWERING, unavailable=True
    )


@pytest.mark.anyio
async def test_the_listing_says_it_once_quietly_and_asks_podman_once(
    tmp_path: Path, podman: Path
) -> None:
    (podman / "answer").write_text("namespaces")
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _local):
        before = info_calls(podman)
        places = (await kernel.call("kernel.places.list"))["places"]
        asked = info_calls(podman) - before
        problems = (await kernel.call("kernel.problems.list"))["problems"]
        lines = (await kernel.call("kernel.setup.list"))["lines"]
        (podman / "answer").write_text("rootless")
        ready = (await kernel.call("kernel.places.list"))["places"]

    (listed,) = (place for place in places if place["id"] == "container")
    assert listed["reachable"] is False
    assert listed["unavailable"] is True
    assert listed["reason"] == NO_USER_NAMESPACES
    assert asked == 1
    assert [problem for problem in problems if problem["id"] == "container"] == []
    (line,) = (line for line in lines if line["id"] == "place.container")
    assert line["state"] == "missing"
    assert line["reason"] == f"Unavailable on this computer. {NO_USER_NAMESPACES}"
    assert line["reason"].count("user namespaces") == 1
    (back,) = (place for place in ready if place["id"] == "container")
    assert back["reachable"] is True
    assert "unavailable" not in back
    assert back.get("reason") is None

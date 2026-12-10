"""Container API scenarios that run independently of Chromium."""

from pathlib import Path

import pytest

from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.places import PLACES, PlaceError, TerminalNotFoundError, TerminalSpec
from qoqpit.testing.fake_harness import FakeHarness
from tests.container_fixture import fake_terminal, guest_commit, new_repo, resources, run_podman
from tests.container_git import run
from tests.sessions import refusal
from tests.test_sessions_local import running

podman = pytest.fixture(run_podman, name="podman")


@pytest.mark.anyio
async def test_container_api_recovers_same_container_resumes_and_ends(
    tmp_path: Path,
    podman: Path,
) -> None:
    repo, data = new_repo(tmp_path), tmp_path / "data"
    harness = fake_terminal()
    async with running(data, harness) as (kernel, _local):
        params = {"harness": "fake", "place": "container", "folder": str(repo)}
        places = (await kernel.call("kernel.terminals.list"))["places"]
        container_place = next(place for place in places if place["id"] == "container")
        assert container_place["worktreeOnly"]
        assert container_place["reachable"]
        assert (
            await kernel.call(
                "kernel.sessions.workspaceOptions", {"place": "container", "folder": str(repo)}
            )
        )["worktree"]
        refused = await refusal(kernel, "kernel.sessions.create", params)
        assert "separate Git worktree" in refused.data["reason"]
        mixed = await refusal(
            kernel, "kernel.sessions.create", params | {"workspace": "worktree", "runInProot": True}
        )
        assert "PRoot cannot be selected" in mixed.data["reason"]
        session = await kernel.call("kernel.sessions.create", params | {"workspace": "worktree"})
        key = {"id": session["id"]}
        folder = Path(session["folder"])
        ref = f"refs/heads/{session['worktree']['branch']}"
        (container,) = resources(podman, "container").values()
        worker = kernel.sessions.live[session["id"]].place
        assert worker is not None
        for text in ("first", "second"):
            assert not await guest_commit(worker, folder, text)
            assert run(repo, "show", f"{ref}:data.txt") == text
            tip = await worker.run(["git", "rev-parse", "HEAD"], 4, str(folder))
            assert tip.stdout.decode().strip() == run(repo, "rev-parse", ref)
            assert next(iter(resources(podman, "container").values()))["Id"] == container["Id"]
        assert run(repo, "show", "main:data.txt") == "baseline"

    async with running(data, harness) as (kernel, _local):
        assert (await kernel.call("kernel.sessions.get", key))["state"] == "idle"
        await kernel.call(
            "kernel.terminals.end", {"place": "container", "name": session["terminal"]}
        )

    async with running(data, harness) as (kernel, _local):
        assert (await kernel.call("kernel.sessions.get", key))["state"] == "interrupted"
        resumed = await kernel.call("kernel.sessions.resume", key)
        assert resumed["state"] == "idle"
        assert resumed["conversation"] == session["conversation"]
        assert next(iter(resources(podman, "container").values()))["Id"] == container["Id"]
        ended = await kernel.call("kernel.sessions.end", key)
        assert ended["state"] == "ended"
        assert not ended["worktree"]["removed"]
        assert not resources(podman, "container")
        assert not resources(podman, "network")


@pytest.mark.anyio
async def test_container_place_has_no_commands_or_files_outside_a_session(
    tmp_path: Path,
    podman: Path,
) -> None:
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _local):
        place = kernel.contributions.of(PLACES)["container"].implementation
        assert isinstance(place, ContainerPlace)
        with pytest.raises(PlaceError, match="Start a session"):
            await place.start(TerminalSpec("unscoped", ["true"]))
        with pytest.raises(TerminalNotFoundError):
            await place.end("unscoped")
        with pytest.raises(PlaceError, match="needs a running session"):
            await place.run(["true"], time_limit=1)
        file_operations = (
            place.prepare("unscoped", {"file": b"private"}),
            place.discard("unscoped"),
            place.read_file(str(tmp_path / "file")),
        )
        for operation in file_operations:
            with pytest.raises(PlaceError, match="need a running session"):
                await operation
        with pytest.raises(PlaceError, match="need a running session"):
            place.follow(str(tmp_path / "file"))
        assert await place.terminals() == []
    assert not resources(podman, "container")
    assert not resources(podman, "network")


@pytest.mark.anyio
async def test_a_missing_container_is_recreated_only_when_the_session_is_resumed(
    tmp_path: Path,
    podman: Path,
) -> None:
    repo, data = new_repo(tmp_path), tmp_path / "data"
    harness = FakeHarness()
    async with running(data, harness) as (kernel, _local):
        session = await kernel.call(
            "kernel.sessions.create",
            {"harness": "fake", "place": "container", "folder": str(repo), "workspace": "worktree"},
        )
        key = {"id": session["id"]}
        place = kernel.contributions.of(PLACES)["container"].implementation
        assert isinstance(place, ContainerPlace)
        runtime = place.runtime(session["id"])

    await runtime.remove()
    async with running(data, harness) as (kernel, _local):
        interrupted = await kernel.call("kernel.sessions.get", key)
        assert interrupted["state"] == "interrupted"
        assert not resources(podman, "container")
        resumed = await kernel.call("kernel.sessions.resume", key)
        assert resumed["state"] == "idle"
        assert resumed["conversation"] == session["conversation"]
        assert resumed["worktree"] == session["worktree"]
        assert resources(podman, "container")
        await kernel.call("kernel.sessions.end", key)
    assert not resources(podman, "container")
    assert not resources(podman, "network")


@pytest.mark.anyio
@pytest.mark.usefixtures("podman")
async def test_the_container_image_is_chosen_from_the_images_podman_lists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    named = "localhost/qoqpit-session:latest <none>:<none> localhost/py:3 localhost/py:3"
    monkeypatch.setenv("QOQPIT_PROBE_IMAGES", named)
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _local):
        listed = {s["key"]: s for s in (await kernel.call("kernel.settings.list"))["settings"]}
        found = await kernel.call("container-place.images")
        monkeypatch.setenv("QOQPIT_PROBE_IMAGES_FAIL", "1")
        failed = await kernel.call("container-place.images")

    image, places = listed["container-place.image"], listed["container-place.places"]
    assert (image["offered"], image["listed"]) == ("container-place.images", True)
    assert (places["offered"], places["listed"]) == (None, False)
    assert found == {
        "values": [
            {
                "value": "localhost/qoqpit-session:latest",
                "label": "localhost/qoqpit-session:latest",
            },
            {"value": "localhost/py:3", "label": "localhost/py:3"},
        ],
        "reason": None,
        "unfinished": False,
    }
    assert failed == {
        "values": [],
        "reason": "Podman could not list the images installed on this computer. Run "
        "`podman --remote=false images` in a terminal to see why, then open this page again.",
        "unfinished": False,
    }

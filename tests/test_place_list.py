"""The list of places and their making, starting, stopping and deleting through the public
API, with stand-in places: what each says of itself, a refusal with its figures, a place
with sessions, the kernel's own computer, and the SSH and container plugins' forms."""

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.place_lifecycle import LIFECYCLE_PROVIDERS, LifecycleError
from qoqpit.kernel.places import PLACES, Place
from qoqpit.kernel.ssh_place import SshPlace
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.place_lifecycle import (
    FakeLifecycleProvider,
    FakeManagedPlace,
    FakeRemovablePlace,
)
from tests.sessions import create, listed, refusal

pytestmark = pytest.mark.anyio


class Stand:
    """A kernel with the fake harness, a fake machine provider and a place it can forget."""

    def __init__(self, kernel: Kernel) -> None:
        self.kernel = kernel
        self.provider = FakeLifecycleProvider(self.register, kernel.phase_changed)
        self.events: list[str] = []
        kernel.events.listen("kernel.places.changed", self.heard)
        kernel.contributions.add(HARNESSES, "test", FakeHarness())
        kernel.contributions.add(LIFECYCLE_PROVIDERS, "test", self.provider)
        self.remote = FakeRemovablePlace("remote", "Remote", self.forget)
        kernel.contributions.add(PLACES, "test", self.remote)

    def heard(self, payload: ApiModel) -> None:
        self.events.append(payload.model_dump()["id"])

    def register(self, place: Place) -> None:
        self.kernel.contributions.add(PLACES, "test", place)

    def forget(self, place: Place) -> None:
        self.kernel.contributions.remove(PLACES, place.id)

    async def places(self) -> dict[str, dict[str, Any]]:
        found = (await self.kernel.call("kernel.places.list"))["places"]
        return {place["id"]: place for place in found}


@pytest.fixture
async def stand(tmp_path: Path) -> AsyncIterator[Stand]:
    kernel = Kernel(tmp_path / "data")
    stand = Stand(kernel)
    async with kernel.running():
        yield stand


async def test_every_place_says_its_kind_and_the_kernels_own_computer_is_kept(
    stand: Stand,
) -> None:
    places = await stand.places()

    local = places["local"]
    assert (local["plugin"], local["reachable"]) == ("local-place", True)
    assert local["about"] == {
        "kind": "Kernel",
        "icon": "computer",
        "detail": "Where Qoqpit runs",
        "own": True,
        "delete": None,
    }
    assert places["remote"]["about"]["delete"] == {
        "action": "Remove place",
        "effect": "Qoqpit forgets it.",
    }
    assert places["container"]["about"]["delete"] is None
    error = await refusal(stand.kernel, "kernel.places.delete", {"id": "local"})
    assert error.data["reason"] == "this machine may be running the kernel"
    error = await refusal(stand.kernel, "kernel.places.delete", {"id": "container"})
    assert error.data["reason"] == "Qoqpit did not make this place, so it does not delete it"


async def test_a_machine_is_made_from_its_form_started_stopped_and_deleted(
    stand: Stand,
) -> None:
    (provider,) = [
        each
        for each in (await stand.kernel.call("kernel.places.providers"))["providers"]
        if each["id"] == "fake-provider"
    ]
    assert [field["key"] for field in provider["form"]["fields"]] == ["name", "size"]

    made = await stand.kernel.call(
        "kernel.places.create",
        {"provider": "fake-provider", "name": "Build", "options": {"size": "large"}},
    )
    assert (made["id"], made["machine"]["phase"]) == ("fake-1", "starting")
    assert "fake-1" in stand.events
    shown = (await stand.places())["fake-1"]
    assert (shown["about"]["kind"], shown["about"]["delete"]["action"]) == (
        "Fake",
        "Delete machine",
    )
    machine = stand.provider.places[0]
    await machine.settle("running")
    stopped = await stand.kernel.call("kernel.places.stop", {"id": "fake-1"})
    assert stopped["machine"]["phase"] == "stopping"
    await machine.settle("stopped")
    assert (await stand.kernel.call("kernel.places.start", {"id": "fake-1"}))["machine"][
        "phase"
    ] == "starting"
    await machine.settle("running")
    deleted = await stand.kernel.call("kernel.places.delete", {"id": "fake-1"})
    assert deleted["machine"]["phase"] == "deleting"


async def test_a_refusal_of_the_service_keeps_its_reason_and_figures(stand: Stand) -> None:
    stand.provider.refusal = LifecycleError(
        "Fake has 3 of 3 running machines. Stop one, then try again.",
        kind="running",
        count=3,
        limit=3,
    )
    error = await refusal(
        stand.kernel, "kernel.places.create", {"provider": "fake-provider", "name": "More"}
    )

    assert error.data == {
        "reason": "Fake has 3 of 3 running machines. Stop one, then try again.",
        "kind": "running",
        "count": 3,
        "limit": 3,
    }
    assert stand.provider.places == []


async def test_a_machine_qoqpit_did_not_make_is_never_deleted(stand: Stand) -> None:
    other = FakeManagedPlace("other", "Other", stand.kernel.phase_changed, made=False)
    stand.register(other)

    error = await refusal(stand.kernel, "kernel.places.delete", {"id": "other"})

    assert error.data["reason"] == "Qoqpit did not make this place, so it does not delete it"
    assert (await stand.places())["other"]["about"]["delete"] is None
    assert other.machine.phase == "starting"


async def test_deleting_a_place_with_sessions_ends_them_only_when_asked(stand: Stand) -> None:
    session = await create(stand.kernel, place="remote")

    error = await refusal(stand.kernel, "kernel.places.delete", {"id": "remote"})
    assert error.data["reason"] == "sessions may still be running on this place"
    assert "remote" in await stand.places()
    gone = await stand.kernel.call("kernel.places.delete", {"id": "remote", "endSessions": True})

    assert gone == {"id": "remote", "name": "Remote", "machine": None}
    assert "remote" not in await stand.places()
    # Added before the kernel started, it was in the first listing; its going is news.
    assert stand.events.count("remote") == 1
    (ended,) = [each for each in await listed(stand.kernel) if each["id"] == session["id"]]
    assert ended["state"] == "ended"
    error = await refusal(stand.kernel, "kernel.places.start", {"id": "local"})
    assert error.data["reason"] == "this place has no machine lifecycle"


async def setting(kernel: Kernel, key: str) -> list[dict[str, Any]]:
    value: list[dict[str, Any]] = json.loads(
        (await kernel.call("kernel.settings.get", {"key": key}))["value"]
    )
    return value


async def test_an_ssh_place_is_added_from_its_form_kept_and_forgotten(
    stand: Stand, tmp_path: Path
) -> None:
    key = tmp_path / "id_test"
    key.write_text("synthetic")
    params = {"address": "build@stand-in:2222", "key": str(key)}
    made = await stand.kernel.call(
        "kernel.places.create", {"provider": "ssh-place", "name": "Build box", "options": params}
    )

    assert made == {"id": "ssh-build-box", "name": "Build box", "machine": None}
    kept = await setting(stand.kernel, "ssh-place.hosts")
    assert kept == [
        {
            "id": "build-box",
            "name": "Build box",
            "host": "stand-in",
            "user": "build",
            "port": 2222,
            "key": str(key),
        }
    ]
    place = stand.kernel.contributions.of(PLACES)["ssh-build-box"].implementation
    assert isinstance(place, SshPlace)
    assert list(place.endpoint.command[-9:]) == [
        *("-p", "2222", "-l", "build"),
        *("-i", str(key), "-oIdentitiesOnly=yes", "--", "stand-in"),
    ]
    shown = (await stand.places())["ssh-build-box"]["about"]
    assert (shown["kind"], shown["detail"]) == ("SSH", "ssh build@stand-in:2222")

    missing = {"address": "other", "key": str(tmp_path / "none")}
    error = await refusal(
        stand.kernel,
        "kernel.places.create",
        {"provider": "ssh-place", "name": "Other", "options": missing},
    )
    assert error.data["reason"] == (
        f"There is no key file at {tmp_path / 'none'} on the kernel's computer."
    )
    await stand.kernel.call("kernel.places.delete", {"id": "ssh-build-box"})
    assert await setting(stand.kernel, "ssh-place.hosts") == []
    assert "ssh-build-box" not in await stand.places()


async def test_a_change_of_the_ssh_list_applies_at_once_and_keeps_the_unchanged_places(
    stand: Stand,
) -> None:
    provider: Any = stand.kernel.contributions.of(LIFECYCLE_PROVIDERS)["ssh-place"].implementation

    async def keep(*hosts: dict[str, str]) -> dict[str, dict[str, Any]]:
        value = json.dumps(list(hosts))
        await stand.kernel.call("kernel.settings.set", {"key": "ssh-place.hosts", "value": value})
        while provider.changes:
            await asyncio.gather(*provider.changes)
        return {id: place for id, place in (await stand.places()).items() if id.startswith("ssh-")}

    lab = {"id": "lab", "name": "Lab", "host": "stand-in"}
    added = await keep({"id": "work", "name": "Work", "host": "stand-in"}, lab)
    kept = stand.kernel.contributions.of(PLACES)["ssh-lab"].implementation
    renamed = await keep({"id": "work", "name": "Work computer", "host": "stand-in"}, lab)
    same = stand.kernel.contributions.of(PLACES)["ssh-lab"].implementation
    gone = await keep()

    assert sorted(added) == ["ssh-lab", "ssh-work"]
    assert (renamed["ssh-work"]["name"], same is kept) == ("Work computer", True)
    assert gone == {}


async def test_a_container_place_is_added_with_its_image_and_forgotten(stand: Stand) -> None:
    made = await stand.kernel.call(
        "kernel.places.create",
        {"provider": "container-place", "name": "Python", "options": {"image": "localhost/py:3"}},
    )

    assert made["id"] == "container-python"
    assert await setting(stand.kernel, "container-place.places") == [
        {"id": "container-python", "name": "Python", "image": "localhost/py:3"}
    ]
    shown = (await stand.places())["container-python"]
    assert (shown["about"]["kind"], shown["about"]["detail"]) == ("Container", "localhost/py:3")
    assert shown["worktreeOnly"] is True
    await stand.kernel.call("kernel.places.delete", {"id": "container-python"})
    assert await setting(stand.kernel, "container-place.places") == []
    assert "container-python" not in await stand.places()

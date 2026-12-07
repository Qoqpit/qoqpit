"""Public Ona placement policy on a synthetic account."""

from pathlib import Path

import pytest

from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.place_lifecycle import LifecycleError
from tests.ona_place import CREATED, NEW, OWN, PROVIDER, admit_manually, configured
from tests.sessions import refusal

pytestmark = pytest.mark.anyio
UNRELATED = "00000000-0000-4000-8000-000000000024"


async def ona_places(kernel: Kernel) -> set[str]:
    listing = await kernel.call("kernel.terminals.list")
    return {place["id"] for place in listing["places"] if place["id"].startswith("ona-")}


async def test_only_the_created_environment_is_listed_from_the_account_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        kernel = ona.kernel
        created = await kernel.call(
            "kernel.places.create", {"provider": PROVIDER, "name": "Disposable"}
        )
        assert created["id"] == CREATED
        ona.change(visible=True, phase="RUNNING", other=[UNRELATED])
        await ona.refresh()

        assert await ona_places(kernel) == {CREATED}
        assert all({OWN, UNRELATED}.isdisjoint(args) for args in ona.calls())
        data = ona.data / "qoqpit"

    restarted = Kernel(data)
    async with restarted.running():
        assert await ona_places(restarted) == {CREATED}
    assert all({OWN, UNRELATED}.isdisjoint(args) for args in ona.calls())


async def test_manual_admission_and_removal_only_change_the_list_of_places(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        kernel = ona.kernel
        ona.change(name="Existing", visible=True, phase="RUNNING", desired="RUNNING")
        await ona.refresh()
        assert await ona_places(kernel) == set()

        await admit_manually(kernel, NEW, OWN)
        await ona.refresh()
        assert await ona_places(kernel) == {CREATED}

        await admit_manually(kernel)
        await ona.refresh()
        assert await ona_places(kernel) == set()
        assert not ona.lifecycle_calls()
        assert all({NEW, OWN}.isdisjoint(args) for args in ona.calls())


async def test_an_ordinary_refresh_only_lists_the_account_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        before = len(ona.calls())
        await ona.refresh()
        await ona_places(ona.kernel)
        assert [args[2:] for args in ona.calls()[before:]] == [
            ["environment", "list", "-o", "json"]
        ]


async def test_successful_refresh_lists_once_even_when_a_created_place_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        kernel = ona.kernel
        created = await kernel.call(
            "kernel.places.create", {"provider": PROVIDER, "name": "Disposable"}
        )
        assert created["id"] == CREATED
        assert created["machine"]["phase"] == "starting"
        before = len(ona.calls())
        await ona.refresh()
        assert await kernel.call("kernel.places.phase", {"id": CREATED}) == created
        initial = [args[2:] for args in ona.calls()[before:]]

        ona.change(visible=True, phase="RUNNING", desired="RUNNING")
        await ona.refresh()
        for phase in ("STOPPED", "RUNNING"):
            ona.change(visible=False, direct=True, phase=phase, desired=phase)
            before = len(ona.calls())
            await ona.refresh()
            places = (await kernel.call("kernel.terminals.list"))["places"]
            place = next(place for place in places if place["id"] == CREATED)
            assert [args[2:] for args in ona.calls()[before:]] == [
                ["environment", "list", "-o", "json"]
            ]
            assert place["name"] == "Disposable"
            assert place["machine"]["phase"] == "unknown"
            assert not place["reachable"]
            assert (await kernel.call("kernel.places.phase", {"id": CREATED}))["machine"] == place[
                "machine"
            ]
            (provider,) = (await kernel.call("kernel.places.providers"))["providers"]
            assert provider["reason"] is None
        assert initial == [["environment", "list", "-o", "json"]]

        ona.change(visible=True, phase="STOPPED", desired="STOPPED")
        await ona.refresh()
        assert (await kernel.call("kernel.places.phase", {"id": CREATED}))["machine"][
            "phase"
        ] == "stopped"


async def test_manual_id_stays_unavailable_until_it_appears_and_can_be_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        kernel = ona.kernel
        ona.change(name="Unlisted", direct=True, phase="RUNNING", desired="RUNNING")
        await admit_manually(kernel, NEW)
        before = len(ona.calls())
        await ona.refresh()
        assert await ona_places(kernel) == {CREATED}
        place = await kernel.call("kernel.places.phase", {"id": CREATED})
        assert place["machine"]["phase"] == "unknown"
        request = {"place": CREATED, "name": "unavailable", "command": ["true"]}
        assert (await refusal(kernel, "kernel.terminals.start", request)).data["reason"]

        ona.change(visible=True)
        await ona.refresh()
        place = await kernel.call("kernel.places.phase", {"id": CREATED})
        assert (place["name"], place["machine"]["phase"]) == ("Unlisted", "running")

        ona.change(visible=False)
        await ona.refresh()
        await admit_manually(kernel)
        await ona.refresh()
        assert await ona_places(kernel) == set()
        assert [args[2:] for args in ona.calls()[before:]] == [
            ["environment", "list", "-o", "json"]
        ] * 4


async def test_a_real_list_refusal_checks_the_account_and_the_next_refresh_only_lists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        kernel = ona.kernel
        before = len(ona.calls())
        ona.change(listRefused=True)
        with pytest.raises(LifecycleError, match="Ona could not list environments"):
            await ona.refresh()
        (provider,) = (await kernel.call("kernel.places.providers"))["providers"]
        assert provider["reason"].startswith("Ona could not list environments.")
        assert [args[2:] for args in ona.calls()[before:]] == [
            ["environment", "list", "-o", "json"],
            ["whoami", "-o", "json"],
        ]

        before = len(ona.calls())
        ona.change(listRefused=False)
        await ona.refresh()
        (provider,) = (await kernel.call("kernel.places.providers"))["providers"]
        assert provider["reason"] is None
        assert [args[2:] for args in ona.calls()[before:]] == [
            ["environment", "list", "-o", "json"]
        ]


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ("[]", "Ona returned invalid environment details"),
        (
            f'[{{"id":"{OWN}","status":{{"phase":"ENVIRONMENT_PHASE_RUNNING"}}}}]',
            "Ona returned a different environment ID",
        ),
    ],
)
async def test_explicit_lifecycle_rejects_an_invalid_exact_lookup_when_inventory_omits_the_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: str, reason: str
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        kernel = ona.kernel
        created = await kernel.call(
            "kernel.places.create", {"provider": PROVIDER, "name": "Disposable"}
        )
        phase = {"id": created["id"]}
        ona.change(direct=True, phase="STOPPED", desired="RUNNING", directResponse=reply)
        error = await refusal(kernel, "kernel.places.stop", phase)
        assert error.code == REFUSED
        assert error.data["reason"] == reason
        assert (await kernel.call("kernel.places.phase", phase))["machine"]["phase"] == "starting"

        ona.change(directResponse=None)
        before = len(ona.calls())
        await ona.refresh()
        assert (await kernel.call("kernel.places.phase", phase))["machine"]["phase"] == "starting"
        assert [args[2:] for args in ona.calls()[before:]] == [
            ["environment", "list", "-o", "json"]
        ]

        ona.change(visible=True, phase="RUNNING", desired="RUNNING")
        await ona.refresh()
        ona.change(phase="STOPPED", desired="STOPPED")
        await ona.refresh()
        assert (await kernel.call("kernel.places.phase", phase))["machine"]["phase"] == "stopped"
        assert not any(set(args) & {"stop", "start", "delete", "ssh"} for args in ona.calls())


@pytest.mark.parametrize("confirmed", [True, False], ids=["found", "not-found"])
async def test_stop_confirms_a_place_omitted_from_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, confirmed: bool
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        kernel = ona.kernel
        await admit_manually(kernel, NEW)
        ona.change(name="Existing", visible=True, phase="RUNNING", desired="RUNNING")
        await ona.refresh()
        params = {"id": CREATED}
        assert (await kernel.call("kernel.places.phase", params))["machine"]["phase"] == "running"

        ona.change(visible=False, direct=confirmed)
        before_refresh = len(ona.calls())
        await ona.refresh()
        omitted = await kernel.call("kernel.places.phase", params)
        assert (omitted["id"], omitted["name"], omitted["machine"]["phase"]) == (
            CREATED,
            "Existing",
            "unknown",
        )
        assert [args[2:] for args in ona.calls()[before_refresh:]] == [
            ["environment", "list", "-o", "json"]
        ]

        before_stop = len(ona.calls())
        if confirmed:
            result = await kernel.call("kernel.places.stop", params)
            assert (result["id"], result["machine"]["phase"]) == (CREATED, "stopping")
            assert await kernel.call("kernel.places.phase", params) == result
            after_lookup = ["environment", "stop", NEW, "--dont-wait"]
        else:
            error = await refusal(kernel, "kernel.places.stop", params)
            assert error.code == REFUSED
            assert error.data["reason"] == "Ona could not confirm the environment"
            assert await kernel.call("kernel.places.phase", params) == omitted
            after_lookup = ["whoami", "-o", "json"]

        assert [args[2:] for args in ona.calls()[before_stop:]] == [
            ["whoami", "-o", "json"],
            ["environment", "list", "-o", "json"],
            ["environment", "get", NEW, "-o", "json"],
            after_lookup,
        ]


async def test_a_start_quota_refusal_rechecks_the_account_and_keeps_the_provider_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        await admit_manually(ona.kernel, NEW)
        ona.change(name="Parked", visible=True, phase="STOPPED", desired="STOPPED")
        await ona.refresh()
        ona.change(quota="Error: failed_precondition: maximum running environments reached (1/1)")
        before = len(ona.calls())

        result = await refusal(ona.kernel, "kernel.places.start", {"id": CREATED})
        assert result.data["kind"] == "running"
        assert result.data["count"] == result.data["limit"] == 1
        assert [args[2:] for args in ona.calls()[before:]] == [
            ["whoami", "-o", "json"],
            ["environment", "list", "-o", "json"],
            ["environment", "start", NEW, "--dont-wait"],
            ["whoami", "-o", "json"],
        ]

        ona.change(quota=None)
        cached = await refusal(ona.kernel, "kernel.places.start", {"id": CREATED})
        assert cached.data == result.data
        assert ona.lifecycle_calls() == [["start", NEW, "--dont-wait"]]

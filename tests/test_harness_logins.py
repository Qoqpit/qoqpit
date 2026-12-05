import json
import os
import sys
from collections.abc import Callable, Collection, Mapping
from pathlib import Path

import pytest

from qoqpit.kernel.harnesses import HarnessError, Login, LoginTransfer
from qoqpit.kernel.places import PlaceError, TerminalInfo, TerminalSpec
from qoqpit.kernel.session_logins import CarryLogin, select_login, start_with_login
from qoqpit.remote import harness_login
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.harness_login import LoginTestPlace


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("receives", "transfer", "reason"),
    [
        (False, LoginTransfer, "cannot receive a carried login"),
        (True, None, "its login cannot be carried"),
        (True, LoginTransfer, "has no supported login on this computer"),
    ],
)
async def test_reports_why_a_signed_out_place_cannot_get_a_login(
    transfer: Callable[[], LoginTransfer] | None, reason: str, *, receives: bool
) -> None:
    place = LoginTestPlace()
    place.receives_login = receives
    harness = FakeHarness(login=Login(("false",), transfer))
    with pytest.raises(HarnessError, match=reason):
        await select_login(harness, place, "/work", enabled=True)
    assert not place.files


@pytest.mark.anyio
@pytest.mark.parametrize("fails_in_prepare", [False, True])
async def test_a_failed_start_cleans_private_files(*, fails_in_prepare: bool) -> None:
    class RefusedPlace(LoginTestPlace):
        async def prepare(
            self, launch: str, files: Mapping[str, bytes], executable: Collection[str] = ()
        ) -> str:
            prepared = await super().prepare(launch, files, executable)
            if fails_in_prepare:
                raise PlaceError(files["login.json"].decode())
            return prepared

        async def start(self, spec: TerminalSpec) -> TerminalInfo:
            raise PlaceError(f"could not start {spec.name}")

    place = RefusedPlace()
    login = CarryLogin(("false",), LoginTransfer({"FIXTURE_LOGIN": "invented-launch-token"}))
    error = HarnessError if fails_in_prepare else PlaceError
    with pytest.raises(error) as failure:
        await start_with_login(place, TerminalSpec("contract", ("agent",)), login)
    assert "invented-launch-token" not in str(failure.value)
    assert not place.files


@pytest.mark.parametrize(("probe", "injected"), [("true", False), ("false", True)])
def test_handover_uses_private_file_only_when_signed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe: str, *, injected: bool
) -> None:
    envelope = tmp_path / "login.json"
    envelope.write_text(
        json.dumps({"probe": [probe], "environment": {"FIXTURE_CREDS": "{files}/credential"}})
    )
    monkeypatch.setattr(sys, "argv", ["start.py", str(envelope), "agent"])
    monkeypatch.delenv("FIXTURE_CREDS", raising=False)

    def run(program: str, args: list[str]) -> None:
        assert program == "agent"
        assert args == ["agent"]
        assert not envelope.exists()
        assert os.environ.get("FIXTURE_CREDS") == (
            str(tmp_path / "files" / "credential") if injected else None
        )

    monkeypatch.setattr(os, "execvp", run)
    try:
        harness_login.start()
    finally:
        os.environ.pop("FIXTURE_CREDS", None)


@pytest.mark.parametrize(
    ("probe", "reason"),
    [
        (["sh", "-c", "exit 2"], "Could not check the existing harness login"),
        (["no-such-fixture-probe"], "Could not start the harness with its private login"),
    ],
)
def test_uncertain_handover_drops_the_private_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe: list[str], reason: str
) -> None:
    envelope = tmp_path / "login.json"
    envelope.write_text(json.dumps({"probe": probe, "environment": {}}))
    monkeypatch.setattr(sys, "argv", ["start.py", str(envelope), "agent"])
    with pytest.raises(SystemExit, match=reason):
        harness_login.start()
    assert not envelope.exists()

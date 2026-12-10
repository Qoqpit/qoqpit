"""The shared checks for a harness that declares its own login capability."""

import json
from collections.abc import Sequence

import pytest

from qoqpit.kernel.change_records import KINDS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_info import endpoint_info
from qoqpit.kernel.harnesses import FILES, HARNESSES, Harness, LoginTransfer
from qoqpit.kernel.places import CommandResult, TerminalSpec
from qoqpit.kernel.session_logins import (
    CarryLogin,
    login_folder,
    select_login,
    stage,
    start_with_login,
)
from qoqpit.testing.places import FakePlace

OWNER_READ_WRITE = 0o600


class LoginTestPlace(FakePlace):
    receives_login = True


class HarnessLoginContract:
    @pytest.mark.anyio
    async def test_the_public_api_lists_it_once_contributed(self, harness: Harness) -> None:
        kernel = Kernel()
        kernel.contributions.add(HARNESSES, "contract", harness)
        listed = await kernel.call("kernel.harnesses.list")

        capabilities = harness.capabilities
        info = {
            "terminal": capabilities.terminal,
            "resume": capabilities.resume,
            "reportsState": capabilities.reports_state,
            "models": [{"id": model.id, "name": model.name} for model in capabilities.models],
            "loginTransfer": capabilities.login is not None
            and capabilities.login.transfer is not None,
        }
        if capabilities.stop_waiting_for_permission:
            info["stopWaitingForPermission"] = True
        if capabilities.workspace_trust_on_start:
            info["workspaceTrustOnStart"] = True
        if capabilities.model_reader is not None:
            info["readsModels"] = True
        if capabilities.changes is not None:
            info["changes"] = [kind for kind in KINDS if kind in capabilities.changes.kinds]
        if (start := capabilities.start) is not None:
            info["start"] = {
                "efforts": list(start.efforts),
                "permissionModes": [
                    {"id": m.id, "name": m.name, "note": m.note, "unattended": m.unattended}
                    for m in start.permission_modes
                ],
                "compact": list(start.compact),
                "permissionDefault": start.permission_default,
                "compactDefault": start.compact_default,
            }
        if (endpoint := endpoint_info(capabilities.endpoint)) is not None:
            info["endpoint"] = endpoint.model_dump(by_alias=True, exclude_none=True)
        assert {
            "id": harness.id,
            "name": harness.name,
            "plugin": "contract",
            "capabilities": info,
        } in listed["harnesses"]

    @pytest.fixture
    def login_signal(self) -> LoginTransfer:
        return LoginTransfer()

    @pytest.mark.anyio
    async def test_login_is_declared_and_carried_privately(
        self, harness: Harness, login_signal: LoginTransfer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        login = harness.capabilities.login
        if login is None:
            pytest.skip("this harness does not declare its own login check")
        place = LoginTestPlace()
        spec = TerminalSpec("contract", ("agent",), "/work")

        status = 0

        async def run(*_args: object) -> CommandResult:
            return CommandResult(status, b"", b"", timed_out=False)

        monkeypatch.setattr(place, "run", run)
        assert await select_login(harness, place, "/work", enabled=True) is None
        assert not place.files
        if login.transfer is not None:
            assert login_signal.environment or login_signal.files
            status = 1
            selected = await select_login(harness, place, "/work", enabled=True)
            assert selected is not None
            folder = f"{place.LAUNCHES}/{login_folder(spec.name)}"
            if selected.transfer.installer:
                await verify_installer(place, spec, selected, login_signal, monkeypatch)
                return
            carried = await stage(place, spec, selected)
            path = f"{folder}/login.json"
            assert (
                json.loads(await place.read_file(path))["environment"] == login_signal.environment
            )
            assert place.modes[path] == OWNER_READ_WRITE
            for name, content in login_signal.files.items():
                assert await place.read_file(f"{folder}/files/{name}") == content
                assert place.modes[f"{folder}/files/{name}"] == OWNER_READ_WRITE
            assert all(value not in repr(carried) for value in login_signal.environment.values())


async def verify_installer(
    place: LoginTestPlace,
    spec: TerminalSpec,
    selected: CarryLogin,
    login_signal: LoginTransfer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = f"{place.LAUNCHES}/{login_folder(spec.name)}"

    async def run(command: Sequence[str], _limit: float, folder: str | None) -> CommandResult:
        assert folder == spec.folder
        assert list(command) == [
            item.replace(FILES, directory) for item in selected.transfer.installer
        ]
        for name, content in login_signal.files.items():
            path = f"{directory}/{name}"
            assert await place.read_file(path) == content
            assert place.modes[path] == OWNER_READ_WRITE
            assert all(content not in item.encode() for item in command)
        assert not await place.terminals()
        return CommandResult(0, b"", b"", timed_out=False)

    monkeypatch.setattr(place, "run", run)
    assert (await start_with_login(place, spec, selected)).name == spec.name
    assert not place.files

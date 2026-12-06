import sys
from pathlib import Path

import pytest

from tests.ona_place import NEW, PROVIDER, admit_manually, configured, remote_computer
from tests.ssh_place import Computer, force_shell

pytestmark = pytest.mark.anyio
remote = pytest.fixture(remote_computer)
NO_PACKAGE_MANAGER = "The Ona machine does not have a supported package manager."


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        pytest.param(
            ("python3", False),
            "python3 is not installed on the SSH computer",
            id="inventory-without-python",
        ),
        pytest.param(
            ("tmux", False),
            "tmux is not installed on the SSH computer",
            id="inventory-without-tmux",
        ),
        pytest.param(("python3", True), NO_PACKAGE_MANAGER, id="created-without-python"),
        pytest.param(("tmux", True), NO_PACKAGE_MANAGER, id="created-without-tmux"),
        pytest.param(("transport", True), "the SSH connection closed", id="transport"),
    ],
)
async def test_ona_reports_worker_prerequisites_while_hiding_transport_stderr(
    tmp_path: Path,
    remote: Computer,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, bool],
    reason: str,
) -> None:
    missing, created = case
    if missing != "transport":
        restricted = tmp_path / "restricted"
        restricted.mkdir()
        (restricted / "sh").symlink_to("/bin/sh")
        if missing == "tmux":
            (restricted / "python3").symlink_to(sys.executable)
        force_shell(tmp_path / "forced", remote.home, str(restricted))
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        if created:
            await ona.kernel.call(
                "kernel.places.create", {"provider": PROVIDER, "name": "Disposable"}
            )
        else:
            await admit_manually(ona.kernel, NEW)
        ona.change(
            name="Disposable",
            visible=True,
            phase="RUNNING",
            desired="RUNNING",
            sshUnavailable=missing == "transport",
        )
        await ona.refresh()
        state = await ona.place().state()
        assert not state.reachable
        assert state.reason == reason
        if missing != "transport":
            preparing = any(
                "qoqpit_prepare_packages" in arg for args in ona.calls() for arg in args
            )
            assert preparing is created

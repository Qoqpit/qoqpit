import sys
from pathlib import Path

import pytest

from tests.ona_place import PROVIDER, configured, remote_computer
from tests.ssh_place import Computer, force_shell

pytestmark = pytest.mark.anyio
remote = pytest.fixture(remote_computer)


@pytest.mark.parametrize(
    ("missing", "reason"),
    [
        ("python3", "python3 is not installed on the SSH computer"),
        ("tmux", "tmux is not installed on the SSH computer"),
        ("transport", "the SSH connection closed"),
    ],
)
async def test_ona_reports_worker_prerequisites_while_hiding_transport_stderr(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch, missing: str, reason: str
) -> None:
    if missing != "transport":
        restricted = tmp_path / "restricted"
        restricted.mkdir()
        (restricted / "sh").symlink_to("/bin/sh")
        if missing == "tmux":
            (restricted / "python3").symlink_to(sys.executable)
        force_shell(tmp_path / "forced", remote.home, str(restricted))
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        await ona.kernel.call("kernel.places.create", {"provider": PROVIDER, "name": "Disposable"})
        ona.change(visible=True, phase="RUNNING", sshUnavailable=missing == "transport")
        await ona.refresh()
        state = await ona.place().state()
        assert not state.reachable
        assert state.reason == reason

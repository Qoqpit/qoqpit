from pathlib import Path

import anyio
import pytest

from tests.ona_place import NEW, configured, remote_computer, run_manual_check
from tests.ona_prepared_smoke import INSTALL
from tests.ssh_place import Computer, script

pytestmark = pytest.mark.anyio
remote = pytest.fixture(remote_computer)


@pytest.mark.parametrize(
    "mode",
    ["prepared", "unauthorized", "unready", "ambiguous-create"],
)
async def test_manual_preparation_and_synthetic_resume_use_only_the_confirmed_id(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        ona.change(
            automatic=True,
            requirePreparation=True,
            preparationExit={"unauthorized": 77, "unready": 78}.get(mode),
            ambiguousCreate=mode == "ambiguous-create",
        )
        run = await run_manual_check(
            ona,
            module="tests.ona_prepared_smoke",
            source=(
                "--source",
                "https://github.com/mariusz-sieraczkiewicz/qoqpit.git",
                "--class-id",
                "large-eu",
            ),
        )
        mutations = ona.lifecycle_calls()
        assert mutations[0][:3] == [
            "create",
            "https://github.com/mariusz-sieraczkiewicz/qoqpit.git",
            "--class-id=large-eu",
        ]
        preparation = [
            args for args in ona.calls() if any("qoqpit-ona-native-" in arg for arg in args)
        ]
        if mode == "ambiguous-create":
            assert run.returncode == 1
            assert not preparation
            assert len(mutations) == 1
            return
        assert len(preparation) == 2
        assert all(args[:4] == ["environment", "ssh", NEW, "--start=false"] for args in preparation)
        assert b"Create request to first usable native Ona SSH:" in run.stdout
        assert b"Manual package preparation:" in run.stdout
        assert f"Deleted {NEW}".encode() in run.stdout
        if mode == "prepared":
            assert run.returncode == 0, (run.stdout, run.stderr)
            assert [step[:2] for step in mutations[1:]] == [
                [a, NEW] for a in ("stop", "start", "delete")
            ]
            assert b"Create request to first usable Qoqpit worker:" in run.stdout
            assert b"Stopped read and resume were refused." in run.stdout
            assert b"Start after stop to usable SSH:" in run.stdout
            assert b"Explicit resume started a terminal" in run.stdout
            assert b"with the same synthetic session and conversation." in run.stdout
        else:
            assert run.returncode == 1
            assert [step[:2] for step in mutations[1:]] == [["delete", NEW]]
            wording = (
                b"does not grant noninteractive package installation"
                if mode == "unauthorized"
                else b"still needs Python 3.11 or later"
            )
            assert wording in run.stdout
            assert b"Explicit resume" not in run.stdout


@pytest.mark.parametrize("authorized", [True, False])
async def test_manual_installer_stops_at_the_noninteractive_privilege_boundary(
    tmp_path: Path,
    *,
    authorized: bool,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "env").symlink_to("/usr/bin/env")
    trace, ready = tmp_path / "packages", tmp_path / "ready"
    script(bin_dir / "id", "echo 1000")
    for program in ("python3", "tmux"):
        script(bin_dir / program, 'test -f "$SMOKE_READY"')
    script(
        bin_dir / "sudo",
        'test "$1" = -n || exit 1; shift; test "$1" != true || exit 0; exec "$@"'
        if authorized
        else "exit 1",
    )
    script(
        bin_dir / "apt-get",
        'printf \'%s\\n\' "$*" >> "$SMOKE_PACKAGES"; if [ "$1" = -y ]; then : > "$SMOKE_READY"; fi',
    )
    result = await anyio.run_process(
        ["/bin/sh", "-c", INSTALL],
        env={"PATH": str(bin_dir), "SMOKE_PACKAGES": str(trace), "SMOKE_READY": str(ready)},
        check=False,
    )
    if authorized:
        assert result.returncode == 0
        assert result.stdout == b"QOQPIT_PREREQUISITES_READY\n"
        assert trace.read_text().splitlines() == [
            "update",
            "-y --no-install-recommends install python3 tmux",
        ]
    else:
        assert result.returncode == 77
        assert not trace.exists()

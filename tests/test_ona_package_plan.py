"""The Ona installer runs only the host's missing packages without consuming worker stdin."""

import runpy
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryFile
from typing import cast

import anyio
import pytest

from qoqpit.kernel.plugins import BUILT_IN
from tests.ssh_place import script

pytestmark = pytest.mark.anyio
INSTALLER = BUILT_IN / "ona-place" / "prepare.py"
KEEP_WORKER = r"""
qoqpit_installing() { printf '%s\n' preparing; }
qoqpit_prepare_packages || exit "$?"
IFS= read -r worker
printf '%s\n' "$worker"
test "${DEBIAN_FRONTEND-unset}" = unset
"""

MANAGER = r"""
if IFS= read -r inherited; then exit 99; fi
printf '%s\n' "$*" >> "$HOME/packages.log"
if [ "${NEED_NONINTERACTIVE:-}" = yes ] && [ "$1" != update ]; then
    test "${DEBIAN_FRONTEND-unset}" = noninteractive || exit 98
fi
printf 'fake repository output\n'
printf 'private fixture diagnostic\n' >&2
if [ "${FAIL_PACKAGES:-}" = yes ]; then exit 1; fi
for package do
    case "$package" in
        python3)
            if [ "${KEEP_OLD_PYTHON:-}" != yes ]; then
                /bin/ln -sf "$HOME/ready" "$HOME/bin/python3"
            fi ;;
        tmux)
            if [ "${KEEP_MISSING_TMUX:-}" != yes ]; then
                /bin/ln -sf "$HOME/ready" "$HOME/bin/tmux"
            fi ;;
    esac
done
"""


async def run_shell(home: Path, **variables: str) -> CompletedProcess[bytes]:
    installer = cast("str", runpy.run_path(str(INSTALLER))["INSTALL"])
    with TemporaryFile() as worker:
        worker.write(b"worker payload\n")
        worker.seek(0)
        return await anyio.run_process(
            ["/bin/sh", "-c", installer + KEEP_WORKER],
            stdin=worker,
            env={"HOME": str(home), "PATH": str(home / "bin"), **variables},
            check=False,
        )


def tools(home: Path, *, root: bool) -> Path:
    bin_dir = home / "bin"
    bin_dir.mkdir()
    script(home / "ready", "exit 0")
    script(bin_dir / "id", "echo 0" if root else "echo 1000")
    return bin_dir


@pytest.mark.parametrize(
    ("manager", "root", "ready", "arguments"),
    [
        ("apt-get", True, (), ["update", "-y --no-install-recommends install python3 tmux"]),
        ("apt-get", False, (), ["update", "-y --no-install-recommends install python3 tmux"]),
        ("apk", True, ("python3",), ["add --no-cache tmux"]),
        ("dnf", True, ("tmux",), ["-y install python3"]),
    ],
)
async def test_ona_installs_only_missing_packages_and_preserves_worker_stdin(
    tmp_path: Path, manager: str, ready: tuple[str, ...], arguments: list[str], *, root: bool
) -> None:
    bin_dir = tools(tmp_path, root=root)
    for existing in ready:
        script(bin_dir / existing, "exit 0")
    if manager == "dnf":
        script(bin_dir / "python3", "exit 1")
    script(bin_dir / manager, MANAGER)
    (bin_dir / "env").symlink_to("/usr/bin/env")
    script(
        bin_dir / "sudo",
        r"""
test "$1" = -n || exit 1
shift
unset DEBIAN_FRONTEND
printf '%s\n' "$1" >> "$HOME/sudo.log"
exec "$@"
""",
    )
    script(bin_dir / "true", "exit 0")
    run = await run_shell(tmp_path, NEED_NONINTERACTIVE="yes" if manager == "apt-get" else "no")
    assert run.returncode == 0
    assert run.stdout == b"preparing\nworker payload\n"
    assert run.stderr == b""
    assert (tmp_path / "packages.log").read_text().splitlines() == arguments
    assert (tmp_path / "sudo.log").exists() is not root


async def test_ona_skips_the_package_manager_when_both_tools_work(tmp_path: Path) -> None:
    bin_dir = tools(tmp_path, root=False)
    script(bin_dir / "python3", "exit 0")
    script(bin_dir / "tmux", "exit 0")
    script(bin_dir / "apt-get", MANAGER)
    run = await run_shell(tmp_path)
    assert run.returncode == 0
    assert run.stdout == b"worker payload\n"
    assert not (tmp_path / "packages.log").exists()


@pytest.mark.parametrize(
    ("failure", "exit_status"),
    [
        ("no-manager", 69),
        ("no-rights", 77),
        ("manager-fails", 70),
        ("old-python", 78),
        ("no-tmux-afterward", 78),
    ],
)
async def test_ona_reports_a_specific_unready_status_without_remote_diagnostics(
    tmp_path: Path, failure: str, exit_status: int
) -> None:
    bin_dir = tools(tmp_path, root=failure != "no-rights")
    if failure != "no-manager":
        script(bin_dir / "dnf", MANAGER)
    if failure == "no-rights":
        script(bin_dir / "sudo", 'echo "password prompt" >&2; exit 1')
    if failure == "old-python":
        script(bin_dir / "python3", "exit 1")
    run = await run_shell(
        tmp_path,
        FAIL_PACKAGES="yes" if failure == "manager-fails" else "no",
        KEEP_OLD_PYTHON="yes" if failure == "old-python" else "no",
        KEEP_MISSING_TMUX="yes" if failure == "no-tmux-afterward" else "no",
    )
    assert run.returncode == exit_status
    assert run.stderr == b""
    installing = exit_status in {70, 78}
    assert run.stdout == (b"preparing\n" if installing else b"")
    assert (tmp_path / "packages.log").exists() is installing


async def test_ona_stops_after_the_package_manager_fails_to_update(tmp_path: Path) -> None:
    bin_dir = tools(tmp_path, root=True)
    (bin_dir / "env").symlink_to("/usr/bin/env")
    script(bin_dir / "apt-get", MANAGER)
    script(bin_dir / "apk", MANAGER)
    run = await run_shell(tmp_path, FAIL_PACKAGES="yes")
    assert run.returncode == 70
    assert run.stdout == b"preparing\n"
    assert run.stderr == b""
    assert (tmp_path / "packages.log").read_text().splitlines() == ["update"]

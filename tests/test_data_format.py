import errno
import json
import signal
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from qoqpit.kernel.data_format import startup_data
from tests.data_migration_launch import FINAL_SETTINGS, START_SETTINGS
from tests.kernel import Kernel, StartKernel, wait_until_listening


def directory_contents(data: Path) -> dict[Path, bytes | None]:
    return {
        path.relative_to(data): path.read_bytes() if path.is_file() else None
        for path in data.rglob("*")
    }


def _command(mode: str, *arguments: str) -> tuple[str, ...]:
    return (
        sys.executable,
        str(Path(__file__).with_name("data_migration_launch.py")),
        mode,
        *arguments,
    )


def exit_at_startup(kernel: Kernel) -> int:
    try:
        wait_until_listening(kernel)
    except RuntimeError:
        return kernel.process.wait(timeout=10)
    kernel.stop()
    pytest.fail("The kernel started serving.")


def test_legacy_data_acquires_the_version_marker_without_rewriting_records(
    start_kernel: StartKernel, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    settings = b'{ "shared": { "kernel.theme": "dark" }, "futureField": 12 }\n'
    (data / "settings.json").write_bytes(settings)

    kernel = start_kernel()
    assert kernel.call("kernel.settings.get", {"key": "kernel.theme"})["result"]["value"] == "dark"
    assert kernel.stop() == 0

    assert (data / "settings.json").read_bytes() == settings
    assert json.loads((data / "data-format.json").read_bytes()) == {"version": 1}
    assert {path.name for path in data.iterdir()} == {
        ".kernel.lock",
        "data-format.json",
        "settings.json",
    }


@pytest.mark.parametrize("lock_contents", [None, b"321\n"], ids=["without-lock", "with-lock"])
def test_future_format_is_refused_without_changing_any_file(
    start_kernel: StartKernel, tmp_path: Path, lock_contents: bytes | None
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "data-format.json").write_bytes(b'{ "version": 2 }\n')
    (data / "settings.json").write_bytes(b"not valid JSON\n")
    (data / "other").mkdir()
    (data / "other" / "record").write_bytes(b"\x00future data\n")
    if lock_contents is not None:
        (data / ".kernel.lock").write_bytes(lock_contents)
    before = directory_contents(data)

    kernel = start_kernel(wait=False)
    assert exit_at_startup(kernel) == 1

    assert directory_contents(data) == before
    assert "Use a newer Qoqpit" in kernel.log.read_text()


@pytest.mark.parametrize("marker", [b'{"version": true}', b"bad JSON"])
def test_invalid_format_is_refused_without_quarantining_the_marker(
    start_kernel: StartKernel, tmp_path: Path, marker: bytes
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "data-format.json").write_bytes(marker)

    kernel = start_kernel(wait=False)
    assert exit_at_startup(kernel) == 1

    assert directory_contents(data) == {Path("data-format.json"): marker}
    assert "data-format.json" in kernel.log.read_text()


def test_rechecks_version_under_lock_before_recording_the_pid(
    start_kernel: StartKernel, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "data-format.json").write_bytes(b'{"version": 1}')
    (data / ".kernel.lock").write_bytes(b"321\n")
    (data / "settings.json").write_bytes(b"not valid JSON\n")
    before = directory_contents(data)

    kernel = start_kernel(wait=False, command=_command("new-version-under-lock"))
    assert exit_at_startup(kernel) == 1

    before[Path("data-format.json")] = b'{ "version": 7 }\n'
    assert directory_contents(data) == before
    assert "Use a newer Qoqpit" in kernel.log.read_text()


@pytest.fixture
def version_one_data(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    (data / "data-format.json").write_bytes(b'{ "version": 1 }\n')
    (data / "settings.json").write_bytes(START_SETTINGS)
    (data / ".kernel.lock").write_bytes(b"321\n")
    (data / "untouched").write_bytes(b"\x00keep\n")
    (data / "old-record").write_bytes(b"removed by version two\n")
    return data


def test_applies_steps_in_order_once_through_startup(
    start_kernel: StartKernel, version_one_data: Path
) -> None:
    data = version_one_data
    kernel = start_kernel(command=_command("migrate"))
    assert (
        kernel.call("kernel.settings.get", {"key": "kernel.theme"})["result"]["value"] == "system"
    )
    assert kernel.stop() == 0
    assert json.loads((data / "data-format.json").read_bytes()) == {"version": 3}
    assert (data / "new-record").read_bytes() == b"created by version two\n"
    assert not (data / "old-record").exists()
    assert not (data / ".data-migration").exists()
    before = directory_contents(data)

    again = start_kernel(command=_command("restart"))
    assert again.stop() == 0
    before[Path(".kernel.lock")] = f"{again.process.pid}\n".encode()
    assert directory_contents(data) == before


def test_later_step_failure_leaves_the_folder_as_it_was(
    start_kernel: StartKernel, version_one_data: Path
) -> None:
    before = directory_contents(version_one_data)

    kernel = start_kernel(wait=False, command=_command("fail-step"))
    assert exit_at_startup(kernel) == 1

    assert directory_contents(version_one_data) == before
    log = kernel.log.read_text()
    assert "2 to 3" in log
    assert "synthetic conversion failed" in log


def test_failed_replacement_rolls_back_before_exiting(
    start_kernel: StartKernel, version_one_data: Path
) -> None:
    before = directory_contents(version_one_data)

    kernel = start_kernel(wait=False, command=_command("fail-apply"))
    assert exit_at_startup(kernel) == 1

    assert directory_contents(version_one_data) == before
    assert "synthetic migration write failed" in kernel.log.read_text()


def test_interrupted_replacement_is_rolled_back_before_the_kernel_reads(
    start_kernel: StartKernel, version_one_data: Path
) -> None:
    data = version_one_data
    before = directory_contents(data)
    untouched = (data / "untouched").stat().st_ino
    interrupted = start_kernel(wait=False, command=_command("interrupt"))
    assert exit_at_startup(interrupted) == -signal.SIGKILL
    assert (data / "settings.json").read_bytes() == FINAL_SETTINGS
    assert (data / "new-record").is_file()
    assert not (data / "old-record").exists()
    assert (data / "data-format.json").read_bytes() == before[Path("data-format.json")]
    assert (data / ".data-migration" / "journal.json").is_file()

    blocked = start_kernel(wait=False, command=_command("fail-recovery"))
    assert exit_at_startup(blocked) == 1
    assert "synthetic recovery write failed" in blocked.log.read_text()
    assert ".data-migration" in blocked.log.read_text()
    assert (data / ".data-migration" / "journal.json").is_file()

    recovered = start_kernel()
    assert (
        recovered.call("kernel.settings.get", {"key": "kernel.theme"})["result"]["value"] == "dark"
    )
    assert recovered.stop() == 0
    before[Path(".kernel.lock")] = f"{recovered.process.pid}\n".encode()
    assert directory_contents(data) == before
    assert (data / "untouched").stat().st_ino == untouched


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("../outside/record", "is not a data file"),
        (".kernel.lock", "is not a data file"),
        ("data-format.json", "the format marker is written by the kernel"),
        ("link/record", "is not in an existing data directory"),
        ("folder", "is not a regular file"),
    ],
)
def test_a_migration_refuses_paths_outside_its_record_files(
    start_kernel: StartKernel, version_one_data: Path, name: str, reason: str
) -> None:
    data = version_one_data
    outside = data.parent / "outside"
    outside.mkdir()
    (outside / "record").write_bytes(b"untouched outside data\n")
    (data / "link").symlink_to(outside, target_is_directory=True)
    (data / "folder").mkdir()
    before = directory_contents(data)

    kernel = start_kernel(wait=False, command=_command("invalid-path", name))
    assert exit_at_startup(kernel) == 1

    assert reason in kernel.log.read_text()
    assert directory_contents(data) == before
    assert (data / "link").readlink() == outside
    assert (outside / "record").read_bytes() == b"untouched outside data\n"


@pytest.mark.parametrize(
    ("manifest", "reason"),
    [
        ({"target": "invalid", "files": {}}, "invalid migration journal"),
        (
            {"target": 3, "files": {"data-format.json": 0, "settings.json": -1}},
            "invalid journal entry for settings.json",
        ),
        (
            {"target": 3, "files": {"data-format.json": 0, "settings.json": 1}},
            "missing original for settings.json",
        ),
        (
            {"target": 3, "files": {"settings.json": 0}},
            "the journal lacks the original format marker",
        ),
    ],
)
def test_a_damaged_recovery_journal_preserves_data_and_evidence(
    start_kernel: StartKernel, version_one_data: Path, manifest: dict[str, object], reason: str
) -> None:
    data = version_one_data
    staging = data / ".data-migration"
    staging.mkdir()
    (staging / "journal.json").write_text(json.dumps(manifest))
    (staging / "original-0").hardlink_to(data / "data-format.json")
    before = directory_contents(data)

    kernel = start_kernel(wait=False)
    assert exit_at_startup(kernel) == 1

    assert reason in kernel.log.read_text()
    assert directory_contents(data) == before


@pytest.mark.parametrize("layout", ["unrecognized contents", "symbolic link"])
def test_recovery_leaves_an_unrecognized_staging_directory_untouched(
    start_kernel: StartKernel, version_one_data: Path, layout: str
) -> None:
    data = version_one_data
    staging = data / ".data-migration"
    outside = data.parent / "unrelated"
    outside.mkdir()
    if layout == "symbolic link":
        staging.symlink_to(outside, target_is_directory=True)
        reason = "symbolic link"
    else:
        staging.mkdir()
        reason = "unexpected file in the migration directory"
    (staging / "unrecognized").write_bytes(b"untouched evidence\n")
    before = directory_contents(data)

    kernel = start_kernel(wait=False)
    assert exit_at_startup(kernel) == 1

    assert reason in kernel.log.read_text()
    assert directory_contents(data) == before
    assert (staging / "unrecognized").read_bytes() == b"untouched evidence\n"


def test_recovery_clears_staging_interrupted_before_the_journal_is_published(
    start_kernel: StartKernel, version_one_data: Path
) -> None:
    data = version_one_data
    before = directory_contents(data)
    interrupted = start_kernel(wait=False, command=_command("interrupt-before-journal"))
    assert exit_at_startup(interrupted) == -signal.SIGKILL
    staging = data / ".data-migration"
    assert (staging / "replacement").is_file()
    assert not (staging / "journal.json").exists()
    assert (data / "settings.json").read_bytes() == START_SETTINGS

    recovered = start_kernel()
    assert recovered.stop() == 0
    before[Path(".kernel.lock")] = f"{recovered.process.pid}\n".encode()
    assert directory_contents(data) == before


def test_a_lock_io_failure_propagates_instead_of_reporting_an_owner(
    start_kernel: StartKernel, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    with (
        patch("qoqpit.kernel.data_lock.fcntl.flock", side_effect=OSError(errno.EIO, "lock failed")),
        pytest.raises(OSError, match="lock failed") as failed,
        startup_data(data),
    ):
        pytest.fail("The kernel acquired an unusable lock.")
    assert failed.value.errno == errno.EIO
    assert directory_contents(data) == {Path(".kernel.lock"): b""}

    restarted = start_kernel()
    assert restarted.stop() == 0

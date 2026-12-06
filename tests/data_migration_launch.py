"""Run the CLI with test-only version steps and interruptions."""

import os
import signal
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO
from unittest.mock import patch

from qoqpit.kernel import data_format
from qoqpit.kernel.cli import main
from qoqpit.kernel.data import data_dir
from qoqpit.kernel.data_format import FORMAT_FILE, MigrationFiles
from qoqpit.kernel.data_lock import own_data_folder

START_SETTINGS = b'{ "shared": { "kernel.theme": "dark" }, "preserved": true }\n'
FIRST_SETTINGS = START_SETTINGS.replace(b'"dark"', b'"light"')
FINAL_SETTINGS = FIRST_SETTINGS.replace(b'"light"', b'"system"')


def first(files: MigrationFiles) -> None:
    assert files.read("settings.json") == START_SETTINGS
    assert files.read("new-record") is None
    files.write("new-record", b"created by version two\n")
    files.write("old-record", None)
    files.write("settings.json", FIRST_SETTINGS)


def second(files: MigrationFiles) -> None:
    assert files.read("settings.json") == FIRST_SETTINGS
    assert files.read("new-record") == b"created by version two\n"
    assert files.read("old-record") is None
    files.write("settings.json", FINAL_SETTINGS)


def fail_step(files: MigrationFiles) -> None:
    second(files)
    raise ValueError("synthetic conversion failed")


def fail_if_run(_files: MigrationFiles) -> None:
    raise AssertionError("an applied step ran again")


@contextmanager
def version_changed_since_preflight(data: Path) -> Iterator[BinaryIO]:
    with own_data_folder(data) as lock:
        (data / FORMAT_FILE).write_bytes(b'{ "version": 7 }\n')
        yield lock


def launch(mode: str, arguments: list[str]) -> int:
    if mode == "new-version-under-lock":
        with patch.object(data_format, "own_data_folder", version_changed_since_preflight):
            return main(arguments)
    if mode == "invalid-path":
        name, *cli = arguments

        def stage_invalid_path(files: MigrationFiles) -> None:
            files.write(name, b"outside the permitted migration records\n")

        data_format.MIGRATIONS = (stage_invalid_path,)
        return main(cli)
    if mode == "restart":
        data_format.MIGRATIONS = (fail_if_run, fail_if_run)
    elif mode != "fail-recovery":
        data_format.MIGRATIONS = (first, fail_step if mode == "fail-step" else second)

    replace = Path.replace
    settings = data_dir() / "settings.json"
    journal = data_dir() / ".data-migration" / "journal.json"
    write_error = {
        "fail-apply": "synthetic migration write failed",
        "fail-recovery": "synthetic recovery write failed",
    }.get(mode)

    def replace_in_test(source: Path, target: Path) -> Path:
        if target == journal and mode == "interrupt-before-journal":
            os.kill(os.getpid(), signal.SIGKILL)
        if target == settings and write_error is not None:
            raise OSError(write_error)
        result = replace(source, target)
        if target == settings and mode == "interrupt":
            os.kill(os.getpid(), signal.SIGKILL)
        return result

    with patch.object(Path, "replace", replace_in_test):
        return main(arguments)


if __name__ == "__main__":
    sys.exit(launch(sys.argv[1], sys.argv[2:]))

"""Version and prepare the data directory before the kernel reads it."""

import json
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from qoqpit.kernel.data import read_object, sync_directory, write_json
from qoqpit.kernel.data_lock import LOCK_FILE, own_data_folder, report_owner

FORMAT_FILE = "data-format.json"
FIRST_VERSION = 1
MIGRATION_DIR = ".data-migration"
JOURNAL_FILE = "journal.json"
TEMPORARY_FILE = "replacement"
ORIGINAL_PREFIX = "original-"
LOCAL_DATA_ARTIFACTS = frozenset({LOCK_FILE, MIGRATION_DIR})


class DataFormatError(RuntimeError):
    """The data folder cannot be prepared by this kernel."""


def _read_version(data: Path, supported: int) -> int | None:
    path = data / FORMAT_FILE
    try:
        content = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise DataFormatError(f"Cannot read the Qoqpit data format in {path} ({error}).") from error
    version = content.get("version") if isinstance(content, dict) else None
    if type(version) is not int or version < FIRST_VERSION:
        raise DataFormatError(f"Expected a positive integer format version in {path}.")
    if version > supported:
        raise DataFormatError(f"Use a newer Qoqpit to open {data} with data format {version}.")
    return version


def _record_path(data: Path, name: str) -> Path:
    relative = Path(name)
    if (
        not relative.parts
        or relative.is_absolute()
        or ".." in relative.parts
        or relative.parts[0] in LOCAL_DATA_ARTIFACTS
    ):
        raise ValueError(f"{name!r} is not a data file")
    path = data / relative
    if path.resolve() != data.resolve() / relative or not path.parent.is_dir():
        raise ValueError(f"{name!r} is not in an existing data directory")
    if path.exists() and not path.is_file():
        raise ValueError(f"{name!r} is not a regular file")
    return path


class MigrationFiles:
    """The staged changes to regular files in existing data directories."""

    def __init__(self, data: Path) -> None:
        self._data = data
        self.changes: dict[Path, bytes | None] = {}

    def _record(self, name: str) -> Path:
        path = _record_path(self._data, name)
        if path == self._data / FORMAT_FILE:
            raise ValueError("the format marker is written by the kernel")
        return path

    def read(self, name: str) -> bytes | None:
        """Read a file as it would look after the preceding changes."""
        path = self._record(name)
        if path in self.changes:
            return self.changes[path]
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def write(self, name: str, content: bytes | None) -> None:
        """Stage a replacement, or a removal if content is None."""
        self.changes[self._record(name)] = content


# Step i (starting at 1) brings version i to i+1. The released format is version 1.
MIGRATIONS: tuple[Callable[[MigrationFiles], None], ...] = ()


def _replace_record(path: Path, content: bytes | None, work: Path) -> None:
    if content is None:
        path.unlink(missing_ok=True)
    else:
        temporary = work / TEMPORARY_FILE
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
        with temporary.open("xb") as file:
            file.write(content)
            os.fchmod(file.fileno(), mode)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    sync_directory(path.parent)


def _save_journal(data: Path, changes: dict[Path, bytes | None], target: int) -> None:
    work = data / MIGRATION_DIR
    files: dict[str, int | None] = {}
    for slot, path in enumerate(changes):
        relative = path.relative_to(data).as_posix()
        files[relative] = None
        if path.exists():
            saved = work / f"{ORIGINAL_PREFIX}{slot}"
            saved.hardlink_to(path)
            with saved.open("rb") as file:
                os.fsync(file.fileno())
            files[relative] = slot
    manifest = json.dumps({"target": target, "files": files}).encode()
    _replace_record(work / JOURNAL_FILE, manifest, work)
    sync_directory(data)


def _journal_records(data: Path, files: dict[str, object]) -> dict[Path, Path | None]:
    records: dict[Path, Path | None] = {}
    for name, slot in files.items():
        path = _record_path(data, name)
        if slot is None:
            records[path] = None
            continue
        if type(slot) is not int or slot < 0:
            raise ValueError(f"invalid journal entry for {name}")
        saved = data / MIGRATION_DIR / f"{ORIGINAL_PREFIX}{slot}"
        if saved.is_symlink() or not saved.is_file():
            raise ValueError(f"missing original for {name}")
        records[path] = saved
    return records


def _restore(data: Path, files: dict[str, object]) -> None:
    work = data / MIGRATION_DIR
    records = _journal_records(data, files)
    marker = data / FORMAT_FILE
    if marker not in records:
        raise ValueError("the journal lacks the original format marker")
    # Restore the old marker first so a later recovery cannot mistake rollback for a commit.
    for path in (marker, *(record for record in records if record != marker)):
        saved = records[path]
        if saved is None:
            path.unlink(missing_ok=True)
        elif not (path.exists() and path.samefile(saved)):
            temporary = work / TEMPORARY_FILE
            temporary.unlink(missing_ok=True)
            temporary.hardlink_to(saved)
            temporary.replace(path)
        sync_directory(path.parent)


def _read_journal(work: Path) -> tuple[int, dict[str, object]] | None:
    journal = work / JOURNAL_FILE
    manifest = read_object(journal)
    if not manifest and not journal.exists():
        return None
    target, files = manifest.get("target"), manifest.get("files")
    if type(target) is not int or target <= FIRST_VERSION or not isinstance(files, dict):
        raise ValueError("invalid migration journal")
    return target, files


def _discard_staging(work: Path) -> None:
    journal = work / JOURNAL_FILE
    staging = [path for path in work.iterdir() if path != journal]
    for path in staging:
        original_number = path.name.removeprefix(ORIGINAL_PREFIX)
        if path.name != TEMPORARY_FILE and not (
            original_number != path.name and original_number.isdigit()
        ):
            raise ValueError(f"unexpected file in the migration directory ({path.name})")
    # Once the journal is gone, leftover staging can be removed after another interruption.
    journal.unlink(missing_ok=True)
    sync_directory(work)
    for path in staging:
        path.unlink()
    work.rmdir()
    sync_directory(work.parent)


def _recover(data: Path, version: int | None) -> None:
    work = data / MIGRATION_DIR
    if work.is_symlink():
        raise DataFormatError(f"Cannot recover Qoqpit data from the symbolic link {work}.")
    if not work.exists():
        return
    try:
        journal = _read_journal(work)
        if journal is not None:
            target, files = journal
            if version != target:
                _restore(data, files)
        _discard_staging(work)
    except (OSError, TypeError, ValueError) as error:
        raise DataFormatError(f"Cannot recover Qoqpit data from {work} ({error}).") from error


def _apply(data: Path, changes: dict[Path, bytes | None], source: int | None, target: int) -> None:
    work = data / MIGRATION_DIR
    changes[data / FORMAT_FILE] = f'{{"version": {target}}}\n'.encode()
    work.mkdir(mode=0o700)
    try:
        _save_journal(data, changes, target)
        for path, content in changes.items():
            _replace_record(path, content, work)
    except BaseException:
        _recover(data, source)
        raise
    _recover(data, target)


def _prepare(data: Path, version: int | None) -> None:
    current = FIRST_VERSION if version is None else version
    target = FIRST_VERSION + len(MIGRATIONS)
    if current == target:
        if version is None:
            write_json(data / FORMAT_FILE, {"version": current})
            sync_directory(data)
        return
    files = MigrationFiles(data)
    for step in range(current, target):
        try:
            MIGRATIONS[step - FIRST_VERSION](files)
        except Exception as error:
            raise DataFormatError(
                f"Qoqpit migration {step} to {step + 1} failed ({error})."
            ) from error
    _apply(data, files.changes, version, target)


@contextmanager
def startup_data(
    data: Path, *, before_migration: Callable[[], None] | None = None
) -> Iterator[None]:
    """Hold ownership from before preparing the data to the end of service."""
    supported = FIRST_VERSION + len(MIGRATIONS)
    _read_version(data, supported)
    with own_data_folder(data) as lock:
        version = _read_version(data, supported)
        try:
            _recover(data, version)
            if before_migration is not None:
                before_migration()
                version = _read_version(data, supported)
            _prepare(data, version)
        except OSError as error:
            raise DataFormatError(f"Cannot prepare Qoqpit data in {data} ({error}).") from error
        report_owner(lock)
        yield


def validate_data_format(data: Path) -> None:
    _read_version(data, FIRST_VERSION + len(MIGRATIONS))

"""Install a verified copy under the startup lock, with a journal for interruptions."""

import asyncio
import json
import os
import re
import shutil
import stat
from collections.abc import Callable, Coroutine
from dataclasses import replace
from hashlib import file_digest, sha256
from pathlib import Path, PurePosixPath

from qoqpit.kernel.copy_destinations import (
    MAX_COPY_FILE_BYTES,
    CopyDestination,
    CopyError,
    CopyFile,
    CopySnapshot,
)
from qoqpit.kernel.copy_encryption import DIRECTORY as ENCRYPTED
from qoqpit.kernel.copy_encryption import CopyPassphrase, unprotect
from qoqpit.kernel.copy_files import SECRETS, included, private_file
from qoqpit.kernel.copy_state import (
    INSTALLATION,
    CopyState,
    LastCopy,
    Position,
    address_key,
    copy_id,
)
from qoqpit.kernel.data import read_object, sync_directory, write_json
from qoqpit.kernel.data_format import validate_data_format
from qoqpit.kernel.data_lock import LOCK_FILE
from qoqpit.kernel.native_archives import NATIVE_RESTORE, restored_sessions
from qoqpit.kernel.session_records import SESSIONS_FILE

RESTORE = ".copy-restore"
COMPLETE = ".copy-restore-done"
INTENT = "intent.json"
READY = "ready.json"
STAGING = "staged"
_HASH = re.compile(r"[a-f0-9]{64}")
Destination = Callable[[], Coroutine[object, object, CopyDestination]]


def restore_data(
    data: Path, address: str | None, destination: Destination, passphrase: CopyPassphrase
) -> None:
    """Restore before constructing the serving kernel, or resume a committed journal."""
    try:
        _restore(data, address, destination, passphrase)
    except (OSError, ValueError, TypeError) as error:
        raise CopyError(
            "The copy could not be restored. Check the data folder and retry."
        ) from error


def _restore(
    data: Path, address: str | None, destination: Destination, passphrase: CopyPassphrase
) -> None:
    _discard_completed(data / COMPLETE)
    work = data / RESTORE
    if address is not None:
        address = address.strip()
        if not address or "\0" in address:
            raise CopyError("Give a Git backup address with --restore-from.")
    if address is None and not work.exists(follow_symlinks=False):
        return
    reader = asyncio.run(destination())
    if address is not None:
        reader.check_address(address)
    if not work.exists(follow_symlinks=False):
        _check_targets(data, {})
        work.mkdir(mode=0o700)
        sync_directory(data)
    _require_directory(work)
    source = _restore_address(work, address)
    reader.check_address(source)
    if not (work / READY).exists(follow_symlinks=False):
        _check_targets(data, {})
        _remove_work(work / STAGING)
        _stage(work, *asyncio.run(_download(source, reader)), passphrase)
    files = _staged_files(work)
    validate_data_format(work / STAGING)
    _check_targets(data, files)
    for name in sorted(files):
        _install(data, name, files[name])
    _check_targets(data, files)
    work.rename(data / COMPLETE)
    sync_directory(data)
    _discard_completed(data / COMPLETE)


def _restore_address(work: Path, requested: str | None) -> str:
    intent = work / INTENT
    if intent.exists(follow_symlinks=False):
        _require_file(intent)
        source = read_object(intent).get("address")
        if not isinstance(source, str) or not source:
            raise CopyError("The restore journal has no valid backup address.")
        if requested is not None and requested.strip() != source:
            raise CopyError("Finish the interrupted restore from its original backup address.")
        return source
    if not requested or not (source := requested.strip()):
        raise CopyError("Give the original backup address with --restore-from to continue.")
    write_json(intent, {"address": source})
    sync_directory(work)
    return source


async def _download(address: str, reader: CopyDestination) -> tuple[CopySnapshot, CopyState]:
    head = await reader.latest(address)
    if head is None:
        raise CopyError("The repository has no copy. Choose an address with a Qoqpit backup.")
    snapshot = await reader.read(address, expected=head)
    if snapshot.installation != head.installation:
        raise CopyError("The backup belongs to a different installation than the selected copy.")
    key = address_key(reader.id, address)
    last = (
        LastCopy(
            head.created, ENCRYPTED / SECRETS in snapshot.files, tuple(map(str, snapshot.omitted))
        )
        if head.created is not None
        else None
    )
    position = Position(head.revision, saved=last)
    state = CopyState(copy_id(head.installation), {key: position}, restored_from=key)
    return snapshot, state


def _stage(
    work: Path, snapshot: CopySnapshot, state: CopyState, passphrase: CopyPassphrase
) -> None:
    files, protected = {}, {}
    for path, file in snapshot.files.items():
        if path.is_relative_to(ENCRYPTED):
            protected[path] = file
        else:
            files[_copy_path(path.as_posix())] = file
    unlocked = unprotect(snapshot, protected, passphrase)
    if unlocked is None:
        state = replace(state, suspended=state.restored_from)
    else:
        files.update(unlocked)
    files[PurePosixPath(INSTALLATION)] = CopyFile(json.dumps(state.record()).encode() + b"\n")
    sessions = files.get(PurePosixPath(SESSIONS_FILE))
    files[PurePosixPath(NATIVE_RESTORE)] = restored_sessions(sessions)
    if sessions is not None:
        files[PurePosixPath(SESSIONS_FILE)] = _not_running(sessions)
    folder = work / STAGING
    folder.mkdir(mode=0o700)
    hashes = {name.as_posix(): _stage_file(folder, name, file) for name, file in files.items()}
    validate_data_format(folder)
    write_json(work / READY, {"files": hashes})
    sync_directory(work)


def _not_running(kept: CopyFile) -> CopyFile:
    """The sessions without the mark that their agents ran: none ran on this machine, so a
    restored session waits to be resumed by the person."""
    try:
        value = json.loads(kept.content)
        for record in value.get("sessions", []):
            if isinstance(record, dict):
                record.pop("wasRunning", None)
    except (ValueError, TypeError, AttributeError):
        return kept
    return CopyFile(json.dumps(value, indent=2, sort_keys=True).encode())


def _copy_path(text: str, *, installed: bool = False) -> PurePosixPath:
    name = PurePosixPath(text)
    if installed and (text in {INSTALLATION, NATIVE_RESTORE} or private_file(name)):
        return name
    if name.as_posix() != text or "\\" in text or "\0" in text or not included(name):
        raise CopyError("The backup contains a path outside the kept data.")
    return name


def _stage_file(folder: Path, name: PurePosixPath, content: CopyFile) -> str:
    if len(content.content) > MAX_COPY_FILE_BYTES:
        raise CopyError("The backup contains a file over the copy size limit.")
    path = _install_path(folder, name)
    with path.open("xb") as file:
        file.write(content.content)
        os.fchmod(file.fileno(), 0o700 if content.executable else 0o600)
        file.flush()
        os.fsync(file.fileno())
    sync_directory(path.parent)
    return sha256(content.content).hexdigest()


def _staged_files(work: Path) -> dict[PurePosixPath, Path]:
    ready = work / READY
    _require_file(ready)
    stage = work / STAGING
    _require_directory(stage)
    source = read_object(ready).get("files")
    if not isinstance(source, dict) or INSTALLATION not in source:
        raise CopyError("The restore journal is incomplete. Check the data folder.")
    paths = {}
    for text, expected in source.items():
        name = _copy_path(text, installed=True)
        saved = stage / name
        _check_staged_file(saved, stage, expected)
        paths[name] = saved
    return paths


def _check_staged_file(saved: Path, stage: Path, expected: object) -> None:
    _require_file(saved)
    if saved.resolve() != stage.resolve() / saved.relative_to(stage):
        raise CopyError("A staged file points outside the restore journal.")
    if not isinstance(expected, str) or not _HASH.fullmatch(expected):
        raise CopyError("The restore journal contains an invalid file checksum.")
    with saved.open("rb") as file:
        if file_digest(file, "sha256").hexdigest() != expected:
            raise CopyError("A staged file changed after it was read. Check the restore journal.")


def _check_targets(data: Path, files: dict[PurePosixPath, Path]) -> None:
    allowed_folders = {parent for name in files for parent in name.parents}
    for root, folders, names in data.walk(on_error=_walk_error, follow_symlinks=False):
        if root == data:
            if RESTORE in folders:
                folders.remove(RESTORE)
            if LOCK_FILE in names:
                names.remove(LOCK_FILE)
        for folder in folders:
            name = PurePosixPath((root / folder).relative_to(data).as_posix())
            if name not in allowed_folders:
                raise _occupied()
        for filename in names:
            path = root / filename
            name = PurePosixPath(path.relative_to(data).as_posix())
            if name not in files or path.is_symlink() or not path.samefile(files[name]):
                raise _occupied()


def _walk_error(error: OSError) -> None:
    raise error


def _occupied() -> CopyError:
    return CopyError("The data folder already contains data. Restore into an empty folder.")


def _install_path(root: Path, name: PurePosixPath) -> Path:
    folder = root
    for part in name.parts[:-1]:
        parent = folder
        folder = parent / part
        if not folder.exists(follow_symlinks=False):
            folder.mkdir(mode=0o700)
            sync_directory(parent)
        _require_directory(folder)
    return folder / name.name


def _install(data: Path, name: PurePosixPath, saved: Path) -> None:
    target = _install_path(data, name)
    if target.exists(follow_symlinks=False):
        if target.is_symlink() or not target.samefile(saved):
            raise _occupied()
    else:
        target.hardlink_to(saved)
        sync_directory(target.parent)


def _require_directory(path: Path) -> None:
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise CopyError("The restore journal must stay inside the data folder.")


def _require_file(path: Path) -> None:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise CopyError("The restore journal must contain regular files.")


def _remove_work(work: Path) -> None:
    if work.exists(follow_symlinks=False):
        _require_directory(work)
        shutil.rmtree(work)
        sync_directory(work.parent)


def _discard_completed(work: Path) -> None:
    if not work.exists(follow_symlinks=False):
        return
    _require_directory(work)
    entries = list(work.iterdir())
    if entries:
        ready = work / READY
        _require_file(ready)
        if INSTALLATION not in read_object(ready).get("files", {}):
            raise CopyError("The completed restore journal has no installation record.")
        for path in entries:
            if path.name not in {READY, INTENT, STAGING} and not path.name.startswith(
                f".{INTENT}."
            ):
                raise CopyError("The completed restore journal contains unexpected data.")
            if path.name not in {READY, STAGING}:
                _require_file(path)
                path.unlink()
        _remove_work(work / STAGING)
        ready.unlink()
        sync_directory(work)
    work.rmdir()
    sync_directory(work.parent)

"""Bind kept native history to the session, harness, place and conversation that own it."""

import base64
import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any

import anyio
import anyio.to_thread

from qoqpit.kernel.copy_destinations import MAX_COPY_FILE_BYTES, CopyFile, CopySnapshot
from qoqpit.kernel.data import read_object
from qoqpit.kernel.harnesses import HARNESSES, Harness, HarnessError
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.native_history import NativeConversation, NativeHistory
from qoqpit.kernel.places import PLACES, Place, PlaceError
from qoqpit.kernel.record_files import IDENTIFIER
from qoqpit.kernel.session_records import SessionRecord

NATIVE_ARCHIVES = "native-history"
NATIVE_RESTORE = "native-restore.json"
HISTORY_TIMEOUT = 30
log = logging.getLogger(__name__)


def archive_path(session: str) -> PurePosixPath | None:
    if IDENTIFIER.fullmatch(session):
        return PurePosixPath(NATIVE_ARCHIVES, f"{session}.json")
    return None


def restored_sessions(ledger: CopyFile | None) -> CopyFile:
    sessions: dict[str, dict[str, str]] = {}
    if ledger is not None:
        try:
            value = json.loads(ledger.content)
            for record in value.get("sessions", []):
                if isinstance(record, dict) and record.get("ended") is None:
                    identity = _identity(record)
                    if identity is not None:
                        sessions[identity["id"]] = identity
        except (ValueError, TypeError, AttributeError):
            pass
    return CopyFile(_encode(sessions))


def _identity(record: dict[str, Any]) -> dict[str, str] | None:
    identity: dict[str, str] = {}
    for key in ("id", "harness", "place", "conversation"):
        part = record.get(key)
        if not isinstance(part, str) or not part:
            return None
        identity[key] = part
    return identity if archive_path(identity["id"]) is not None else None


def _encode(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def _ref(record: SessionRecord) -> NativeConversation | None:
    if record.conversation and archive_path(record.id) is not None:
        return NativeConversation(record.id, record.conversation, record.folder, record.proot_home)
    return None


class NativeArchives:
    def __init__(self, data: Path | None, kinds: Contributions) -> None:
        self.data = data
        self.kinds = kinds

    async def capture(
        self, records: Iterable[SessionRecord], snapshot: CopySnapshot
    ) -> CopySnapshot:
        files = dict(snapshot.files)
        omitted = set(snapshot.omitted)
        for record in list(records):
            if record.ended is not None or (ref := _ref(record)) is None:
                continue
            path = PurePosixPath(NATIVE_ARCHIVES, f"{record.id}.json")
            try:
                archive = await self._capture(record, ref)
            except (HarnessError, PlaceError, TimeoutError, OSError):
                log.warning("Could not read native history for session %s", record.id)
                archive = None
            if archive is None and self.data is not None:
                try:
                    archive = await anyio.to_thread.run_sync(_kept_archive, self.data, record)
                except HarnessError:
                    log.warning("Could not reuse native history for session %s", record.id)
            if archive is None or len(archive) > MAX_COPY_FILE_BYTES:
                omitted.add(path)
            else:
                files[path] = CopyFile(archive)
        return replace(snapshot, files=files, omitted=tuple(sorted(omitted)))

    async def _capture(self, record: SessionRecord, ref: NativeConversation) -> bytes | None:
        harness = self.kinds.of(HARNESSES).get(record.harness)
        place = self.kinds.of(PLACES).get(record.place)
        if (
            harness is None
            or place is None
            or not isinstance(harness.implementation, NativeHistory)
        ):
            return None
        with anyio.fail_after(HISTORY_TIMEOUT):
            portable = await harness.implementation.export_history(ref, place.implementation)
        if not portable or sum(len(data) for data in portable.values()) > MAX_COPY_FILE_BYTES:
            return None
        return await anyio.to_thread.run_sync(_pack, record, portable)

    async def prepare_resume(self, record: SessionRecord, harness: Harness, place: Place) -> None:
        ref = _ref(record)
        if self.data is None or ref is None:
            return
        payload = await anyio.to_thread.run_sync(_restored_payload, self.data, record)
        if payload is None:
            return
        if not isinstance(harness, NativeHistory):
            raise HarnessError(
                "this harness cannot restore the native history of this conversation"
            )
        with anyio.fail_after(HISTORY_TIMEOUT):
            await harness.import_history(ref, place, payload)


def _pack(record: SessionRecord, portable: Mapping[str, bytes]) -> bytes:
    return _encode(
        {
            "identity": _identity(record.model_dump()),
            "files": {
                name: base64.b64encode(data).decode("ascii") for name, data in portable.items()
            },
        }
    )


def _kept_archive(data: Path, record: SessionRecord) -> bytes | None:
    files = _restored_payload(data, record)
    return _pack(record, files) if files else None


def _restored_payload(data: Path, record: SessionRecord) -> dict[str, bytes] | None:
    expected = _identity(record.model_dump())
    marker = data / NATIVE_RESTORE
    try:
        known = read_object(marker).get(record.id)
        if known is None or known != expected:
            return None
        name = archive_path(record.id)
        if name is None:
            return {}
        path = data / name
        if not path.exists(follow_symlinks=False):
            return {}
        if (
            path.is_symlink()
            or path.parent.is_symlink()
            or path.stat().st_size > MAX_COPY_FILE_BYTES
        ):
            raise HarnessError("the restored native history is not a regular kept file")
        archive = read_object(path)
        if archive.get("identity") != expected:
            raise HarnessError("the restored native history belongs to another conversation")
        files = archive.get("files")
        if not isinstance(files, dict) or not files:
            raise HarnessError("the restored native history contains no conversation files")
        return {key: base64.b64decode(value, validate=True) for key, value in files.items()}
    except (ValueError, OSError, TypeError, AttributeError):
        raise HarnessError("the restored native history could not be read") from None

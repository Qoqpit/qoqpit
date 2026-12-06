"""Schedule copies without holding a store's lock while a destination is working."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import anyio
import anyio.to_thread

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.copy_destinations import (
    COPY_DESTINATIONS,
    CopyChangedError,
    CopyDestination,
    CopyError,
    CopyHead,
    CopySnapshot,
)
from qoqpit.kernel.copy_encryption import DIRECTORY as ENCRYPTED
from qoqpit.kernel.copy_encryption import protect
from qoqpit.kernel.copy_files import SECRETS, collect, included, kept_secrets
from qoqpit.kernel.copy_state import INSTALLATION, CopyState, LastCopy, Position, address_key
from qoqpit.kernel.data import DataWriter, KeptFiles, sync_directory
from qoqpit.kernel.kinds import Contributions

DELAY = 30.0
RETRY = 300.0
COPY_CHANGED = "kernel.copies.changed"
log = logging.getLogger(__name__)


class CopyStatus(ApiModel):
    configured: bool
    last_success: datetime | None
    secrets_included: bool | None
    last_failure: str | None
    omitted: list[str]


class DataCopy:
    def __init__(self, data: Path | None, kinds: Contributions, writer: DataWriter) -> None:
        self.data = data
        self.kinds = kinds
        self.writer = writer
        self.delay = DELAY
        self.retry = RETRY
        self.last_failure: str | None = None
        self.failure_destination: str | None = None
        self.passphrase: bytes | None = None
        self.capture_native: Callable[[CopySnapshot], Awaitable[CopySnapshot]] | None = None
        self.publish: Callable[[], object] = lambda: None
        self._changed = anyio.Event()
        self._status_lock = anyio.Lock()
        self.writer.listen(self.changed)

    def changed(self, path: Path) -> None:
        if self.data is not None and path.is_relative_to(self.data):
            name = PurePosixPath(path.relative_to(self.data).as_posix())
            if included(name) or (self.passphrase and name == SECRETS):
                self._changed.set()

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        if self.data is None:
            yield
            return
        await self._settle_restored_destination(self.data)
        async with anyio.create_task_group() as tasks:
            self._changed.set()
            tasks.start_soon(self._run, self.data)
            try:
                yield
            finally:
                tasks.cancel_scope.cancel()

    async def _run(self, data: Path) -> None:
        while True:
            await self._changed.wait()
            while self._changed.is_set():
                self._changed = anyio.Event()
                with anyio.move_on_after(self.delay):
                    await self._changed.wait()
            key = self._destination_key(self._configured())
            try:
                await self._save(data)
            except CopyChangedError as error:
                await self._failed(data, key, str(error))
            except CopyError as error:
                await self._failed(data, key, str(error))
                await self._retry()
            except OSError:
                await self._failed(data, key, "Check the data folder because it could not be read.")
                await self._retry()

    async def _retry(self) -> None:
        with anyio.move_on_after(self.retry):
            await self._changed.wait()
        self._changed.set()

    async def _failed(self, data: Path, key: str | None, reason: str) -> None:
        log.warning("Could not keep a data copy. %s", reason)
        async with self._status_lock:
            self.failure_destination = key
            self.last_failure = reason
            if key is not None:
                try:
                    state = (await anyio.to_thread.run_sync(CopyState.read, data)) or CopyState()
                    position = state.destinations.get(key, Position(None))
                    if position.failure != reason:
                        await self._record(
                            data, state.positioned(key, replace(position, failure=reason))
                        )
                except (CopyError, OSError):
                    log.warning("Could not record the backup failure in the data folder.")
        self.publish()

    def _configured(self) -> list[tuple[CopyDestination, str]]:
        return [
            (entry.implementation, address)
            for entry in self.kinds.of(COPY_DESTINATIONS).values()
            if (address := entry.implementation.address)
        ]

    @staticmethod
    def _destination_key(configured: list[tuple[CopyDestination, str]]) -> str | None:
        if len(configured) == 1:
            [(destination, address)] = configured
            return address_key(destination.id, address)
        return None

    async def status(self) -> CopyStatus:
        async with self._status_lock:
            configured = self._configured()
            key = self._destination_key(configured)
            position = Position(None)
            failure = self.last_failure if configured and key == self.failure_destination else None
            if self.data is not None and key is not None:
                try:
                    state = await anyio.to_thread.run_sync(CopyState.read, self.data)
                    if state is not None:
                        position = state.destinations.get(key, position)
                except CopyError as error:
                    failure = str(error)
                except OSError:
                    failure = "Check the data folder because the copy status could not be read."
        saved = position.saved
        return CopyStatus(
            configured=bool(configured),
            last_success=saved.at if saved is not None else None,
            secrets_included=saved.secrets if saved is not None else None,
            last_failure=failure or position.failure,
            omitted=list(saved.omitted) if saved is not None else [],
        )

    async def _settle_restored_destination(self, data: Path) -> None:
        try:
            state = await anyio.to_thread.run_sync(CopyState.read, data)
            if state is None or state.restored_from is None:
                return
            configured = self._configured()
            key = self._destination_key(configured)
            suspended = state.suspended or (key if key != state.restored_from else None)
            await self._record(data, replace(state, restored_from=None, suspended=suspended))
        except CopyError as error:
            await self._failed(data, self._destination_key(self._configured()), str(error))
        except OSError:
            await self._failed(
                data, None, "Check the data folder because the copy identity could not be saved."
            )

    async def _save(self, data: Path) -> None:
        configured = self._configured()
        if not configured:
            self.last_failure = None
            return
        if len(configured) != 1:
            raise CopyChangedError("Choose one backup destination because more than one is set.")
        destination, address = configured[0]
        key = address_key(destination.id, address)
        state = (await anyio.to_thread.run_sync(CopyState.read, data)) or CopyState()
        state.configuration(key)
        latest = await destination.latest(address)
        if self._changed.is_set():
            return
        state.verify(key, latest)
        generation = self.writer.generation()
        if generation is None:
            self._changed.set()
            return
        snapshot = await anyio.to_thread.run_sync(collect, data, state.installation)
        if self.passphrase:
            snapshot = await self._protected_copy(data, snapshot, self.passphrase)
        if generation != self.writer.generation() or self._changed.is_set():
            self._changed.set()
            return
        state = replace(state, suspended=None)
        preceding = latest.revision if latest is not None else None
        position = state.destinations.get(key, Position(None))

        async def remember(head: CopyHead) -> None:
            pending = replace(position, revision=preceding, pending=head.revision)
            await self._record(data, state.positioned(key, pending))

        kept = await destination.keep(address, snapshot, expected=latest, before_keep=remember)
        result = LastCopy(
            datetime.now(UTC),
            ENCRYPTED / SECRETS in snapshot.files,
            tuple(map(str, snapshot.omitted)),
        )
        async with self._status_lock:
            await self._record(data, state.positioned(key, Position(kept.revision, saved=result)))
            self.last_failure = None
        self.publish()

    async def _protected_copy(
        self, data: Path, snapshot: CopySnapshot, passphrase: bytes
    ) -> CopySnapshot:
        if secret := await anyio.to_thread.run_sync(kept_secrets, data):
            snapshot = replace(snapshot, files={**snapshot.files, SECRETS: secret})
        if self.capture_native is not None:
            snapshot = await self.capture_native(snapshot)
        return await anyio.to_thread.run_sync(protect, snapshot, passphrase)

    async def _record(self, data: Path, state: CopyState) -> None:
        def keep(files: KeptFiles) -> None:
            files.json(data / INSTALLATION, state.record())
            sync_directory(data)

        await self.writer.commit(keep)


def declare(kernel: Namespace, copies: DataCopy) -> None:
    kernel.topic("copies.changed", NoParams, "The outcome of an automatic data copy changed.")

    @kernel.method("copies.status")
    async def status(_params: NoParams) -> CopyStatus:
        """Whether a destination is set, the last success and failure, and omitted files."""
        return await copies.status()

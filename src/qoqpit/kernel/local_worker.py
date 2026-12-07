"""Run the place worker on the kernel computer, on the existing local tmux socket."""

import asyncio
import sys
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path

import anyio

from qoqpit.kernel.places import (
    CommandResult,
    PlaceState,
    PlaceUnreachableError,
    TerminalProgramMissingError,
)
from qoqpit.kernel.ssh_place import CONNECT, WorkerPlace, worker_path
from qoqpit.kernel.ssh_transport import Transport
from qoqpit.remote.ssh_place import FollowCursor, Worker


class LocalTransport(Transport):
    connection = "the local worker connection"
    computer = "this computer"
    worker = "the local worker"
    wait_for_cancel = True
    missing_program_error = TerminalProgramMissingError


class LocalWorkerPlace(WorkerPlace):
    id = "local"
    name = "This computer"
    credential_scope = "local"
    connection = LocalTransport.connection
    computer = LocalTransport.computer
    description = "the local place"

    def __init__(self, root: Path | None, report: Callable[[str, PlaceState], None]) -> None:
        super().__init__(report)
        self.root = root.absolute() if root is not None else None

    def check_connection(self) -> None:
        self._require_root()

    def _require_root(self) -> Path:
        if self.root is None:
            raise PlaceUnreachableError("the kernel has no data directory for the tmux socket")
        return self.root

    async def _open(self) -> Transport:
        try:
            transport = await LocalTransport.open(
                (
                    sys.executable,
                    "-I",
                    "-u",
                    "-X",
                    "utf8",
                    str(worker_path()),
                    str(self._require_root()),
                    "",
                ),
                None,
                private_errors=False,
            )
        except FileNotFoundError as error:
            raise PlaceUnreachableError("Python is not available on the kernel computer") from error
        try:
            async with asyncio.timeout(CONNECT):
                await transport.ready
        except BaseException as error:
            with anyio.CancelScope(shield=True):
                await transport.close()
            if isinstance(error, TimeoutError):
                raise PlaceUnreachableError("this computer timed out during connection") from error
            raise
        return transport

    async def _follow_origin(self, path: str) -> tuple[FollowCursor, bool]:
        start: FollowCursor = (None, 0, "")
        found = await anyio.to_thread.run_sync(partial(Worker.read_follow, path, start, tail=True))
        if found is not None:
            identity, offset, anchor, _, _ = found
            start = identity, offset, anchor
        return start, False

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        local = await anyio.to_thread.run_sync(Path(folder or ".").absolute)
        return await super().run(command, time_limit, str(local))

"""Requests over one SSH worker's pipes and its tmux control streams."""

import asyncio
import base64
import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from itertools import count
from typing import Any, Self

import anyio

from qoqpit.kernel.places import (
    PlaceError,
    PlaceUnreachableError,
    TerminalExistsError,
    TerminalFolderMissingError,
    TerminalNotFoundError,
)
from qoqpit.kernel.processes import finished, started

ERRORS = {
    "unreachable": PlaceUnreachableError,
    "file": FileNotFoundError,
    "exists": TerminalExistsError,
    "missing_folder": TerminalFolderMissingError,
    "terminal": TerminalNotFoundError,
}


class Transport:
    connection = "the SSH connection"
    computer = "the SSH computer"
    worker = "the SSH worker"
    wait_for_cancel = False
    missing_program_error: type[PlaceError] = PlaceError

    @classmethod
    async def open(
        cls, command: Sequence[str], environment: Mapping[str, str] | None, *, private_errors: bool
    ) -> Self:
        loop = asyncio.get_running_loop()
        streams = asyncio.subprocess.SubprocessStreamProtocol(limit=1 << 27, loop=loop)

        async def stop(opened: tuple[asyncio.SubprocessTransport, object]) -> None:
            opened[0].close()
            await asyncio.subprocess.Process(opened[0], streams, loop).wait()

        pipes, _ = await started(
            loop.subprocess_exec(
                lambda: streams,
                *command,
                env=environment,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            ),
            stop,
        )
        return cls(
            asyncio.subprocess.Process(pipes, streams, loop), pipes, private_errors=private_errors
        )

    def __init__(
        self,
        process: asyncio.subprocess.Process,
        pipes: asyncio.SubprocessTransport,
        *,
        private_errors: bool,
    ) -> None:
        if process.stdin is None or process.stdout is None or process.stderr is None:
            raise ValueError("the place worker needs three pipes")
        self.process, self.stdin, self.stdout = process, process.stdin, process.stdout
        self.pipes = pipes
        self.stderr_tail = b""
        self.stderr = asyncio.create_task(self._errors(process.stderr))
        self.ready: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self.pending = {0: self.ready}
        self.on_preparing: Callable[[], None] | None = None
        self.ids = count(1)
        self.failure: str | None = None
        self.failed = asyncio.Event()
        self.last_reply = asyncio.get_running_loop().time()
        self.private_errors = private_errors
        self.reader = asyncio.create_task(self._read())

    async def _errors(self, stream: asyncio.StreamReader) -> None:
        while chunk := await stream.read(4096):
            self.stderr_tail = (self.stderr_tail + chunk)[-8192:]

    def _fail(self, reason: str) -> None:
        if self.failure is not None:
            return
        self.failure = reason
        for future in self.pending.values():
            if not future.done():
                future.set_exception(PlaceUnreachableError(reason))
        self.pending.clear()
        self.failed.set()
        if not self.stdin.is_closing():
            self.stdin.transport.abort()

    async def _read(self) -> None:
        reason = f"{self.connection} closed"
        clock = asyncio.get_running_loop().time
        try:
            while line := await self.stdout.readline():
                id, kind, value = json.loads(line)
                self.last_reply = clock()
                if id == 0 and kind == "preparing" and self.on_preparing is not None:
                    if self.pending.get(0) is self.ready and not self.ready.done():
                        self.on_preparing()
                    continue
                if (future := self.pending.pop(id, None)) is not None and not future.done():
                    if kind == "ok":
                        future.set_result(value)
                    elif kind == "missing_program":
                        future.set_exception(
                            self.missing_program_error(
                                f"{value} is not installed on {self.computer}"
                            )
                        )
                    else:
                        future.set_exception(ERRORS.get(kind, PlaceError)(value))
            await asyncio.sleep(
                0
            )  # Collect diagnostics already readable without waiting for stderr EOF.
            if not self.private_errors:
                reason = self.stderr_tail.decode(errors="replace").strip() or reason
        except (ValueError, TypeError) as error:
            reason = f"invalid reply from {self.computer}: {error}"
        finally:
            self._fail(reason)

    def _send(self, id: int, operation: str, args: tuple[object, ...]) -> None:
        self.stdin.write(json.dumps([id, operation, args], separators=(",", ":")).encode() + b"\n")

    async def ask(self, operation: str, *args: object) -> Any:
        if self.failure is not None:
            raise PlaceUnreachableError(self.failure)
        id = next(self.ids)
        future = self.pending[id] = asyncio.get_running_loop().create_future()
        try:
            self._send(id, operation, args)
            await self.stdin.drain()
            return await future
        except (BrokenPipeError, ConnectionResetError) as error:
            self._fail(f"{self.connection} closed")
            raise PlaceUnreachableError(self.failure) from error
        finally:
            if self.pending.pop(id, None) is not None:
                future.cancel()
                if not self.stdin.is_closing():
                    await self._cancel_request(id)
            elif not future.cancelled():
                # The reader can finish the reply while drain fails or is cancelled.
                future.exception()

    async def _cancel_request(self, id: int) -> None:
        if not self.wait_for_cancel:
            self._send(id, "cancel", ())
            return
        # Local cancellation returns after the worker has reaped the command and closed its pipes.
        receipt = next(self.ids)
        completion = self.pending[receipt] = asyncio.get_running_loop().create_future()
        self._send(id, "cancel", (receipt,))
        with anyio.CancelScope(shield=True), suppress(PlaceUnreachableError):
            while not completion.done():
                try:
                    await asyncio.shield(completion)
                except asyncio.CancelledError:
                    continue
            completion.result()

    async def close(self) -> None:
        """Stop the worker and collect it, also when the caller is cancelled meanwhile."""
        await finished(self._close())

    async def _close(self) -> None:
        self.stdin.close()
        try:
            async with asyncio.timeout(2):
                await self.process.wait()
        except TimeoutError:
            self.pipes.close()
            await self.process.wait()
        finally:
            self.pipes.close()
        await asyncio.shield(self.reader)
        await asyncio.shield(self.stderr)

    async def watchdog(self, interval: float, limit: float) -> None:
        clock = asyncio.get_running_loop().time
        while not self.failed.is_set():
            if (wait := self.last_reply + interval - clock()) > 0:
                await asyncio.sleep(wait)
                continue
            try:
                async with asyncio.timeout(limit):
                    await self.ask("ping")
            except PlaceUnreachableError:
                return
            except (TimeoutError, PlaceError):
                self._fail(f"{self.worker} did not answer a ping")

    async def wait_for_change(self, activity: asyncio.Event, limit: float | None) -> None:
        change = asyncio.create_task(activity.wait())
        failure = asyncio.create_task(self.failed.wait())
        try:
            await asyncio.wait(
                (failure, change), timeout=limit, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            change.cancel()
            failure.cancel()
            await asyncio.gather(change, failure, return_exceptions=True)


@dataclass
class Control:
    transport: Transport
    handle: str
    buffer: bytes = b""

    async def readline(self) -> bytes:
        while b"\n" not in self.buffer:
            chunk = base64.b64decode(await self.transport.ask("output", self.handle))
            if not chunk:
                line, self.buffer = self.buffer, b""
                return line
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return line + b"\n"

    async def write(self, data: bytes) -> None:
        await self.transport.ask("input", self.handle, base64.b64encode(data).decode())

    async def close(self) -> None:
        with anyio.CancelScope(shield=True), suppress(PlaceUnreachableError):
            await self.transport.ask("detach", self.handle)

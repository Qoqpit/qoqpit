"""Commands to a terminal, serialised in the order the API accepts them."""

import asyncio
from collections.abc import Awaitable, Callable

from qoqpit.kernel.places import (
    Attachment,
    InputUncertainError,
    Place,
    TerminalInfo,
    TerminalNotFoundError,
)


class Typist:
    """Types into one terminal and resizes it, one request at a time, in arrival order."""

    def __init__(self, place: Place, name: str) -> None:
        self.place, self.name = place, name
        self.lock = asyncio.Lock()
        self.retired = False
        self.task: asyncio.Task[None] | None = None
        self.attachment: asyncio.Future[Attachment] | None = None

    async def _hold(self, ready: asyncio.Future[Attachment]) -> None:
        try:
            async with self.place.attach(self.name) as attachment:
                ready.set_result(attachment)
                while await attachment.read():
                    pass
        except Exception as failure:  # noqa: BLE001 - the request that waits for it gets it
            if not ready.done():
                ready.set_exception(failure)

    async def _attached(self) -> Attachment:
        if self.retired:
            raise TerminalNotFoundError(self.name)
        if self.task is None or self.task.done() or self.attachment is None:
            self.attachment = asyncio.get_running_loop().create_future()
            self.task = asyncio.create_task(self._hold(self.attachment))
        return await self.attachment

    async def do(
        self, action: Callable[[Attachment], Awaitable[None]], *, repeatable: bool
    ) -> None:
        """Run `action` on the attachment. Retry once on a new attachment if this one
        was already detached or the action is repeatable. Unconfirmed input stays uncertain."""
        async with self.lock:
            for attempt in range(2):
                attachment = await self._attached()
                try:
                    await action(attachment)
                except TerminalNotFoundError:
                    self.close()
                    if attempt:
                        raise
                except OSError as failure:
                    self.close()
                    if not repeatable:
                        raise InputUncertainError(str(failure)) from None
                    if attempt:
                        raise
                else:
                    return

    async def _info(self) -> TerminalInfo:
        for info in await self.place.terminals():
            if info.name == self.name:
                return info
        raise TerminalNotFoundError(self.name)

    async def resize(self, width: int, height: int) -> TerminalInfo | None:
        before: TerminalInfo | None = None
        changed: TerminalInfo | None = None

        async def apply(attachment: Attachment) -> None:
            nonlocal before, changed
            if before is None:
                before = await self._info()
            await attachment.resize(width, height)
            actual = await self._info()
            if actual.pid != before.pid:
                raise TerminalNotFoundError(self.name)
            if (actual.width, actual.height) != (before.width, before.height):
                changed = actual

        await self.do(apply, repeatable=True)
        return changed

    def close(self, *, retire: bool = False) -> None:
        if retire:
            self.retired = True
            if self.attachment is not None and not self.attachment.done():
                self.attachment.set_exception(TerminalNotFoundError(self.name))
        if self.task is not None:
            self.task.cancel()
        self.task = self.attachment = None

"""Share a tmux control client while keeping each view's screen and unread output."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from weakref import WeakValueDictionary

import anyio

from qoqpit.kernel.places import Place, PlaceUnreachableError, TerminalInfo, TerminalNotFoundError
from qoqpit.kernel.tmux import TmuxAttachment

BUFFER = 1 << 20
RETRY = 0.1
OpenControl = Callable[[str], AbstractAsyncContextManager[TmuxAttachment]]


class SharedTmux:
    def __init__(self, place: Place, open_control: OpenControl) -> None:
        self.place, self.open_control = place, open_control
        self.clients: dict[str, Client] = {}
        self.locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.closed = False

    @asynccontextmanager
    async def attach(self, name: str) -> AsyncIterator["View"]:
        lock = self.locks.setdefault(name, asyncio.Lock())
        async with lock:
            if self.closed:
                raise PlaceUnreachableError("the place is closed")
            client = self.clients.get(name)
            if client is None or client.finished:
                client = self.clients[name] = Client(self, name)
            view = View(client)
            client.views.add(view)
        try:
            if await client.connected() is None and view.screen is None:
                raise TerminalNotFoundError(name)
            yield view
        finally:
            with anyio.CancelScope(shield=True):
                async with lock:
                    client.views.discard(view)
                    if not client.views and self.clients.get(name) is client:
                        try:
                            await client.close()
                        finally:
                            self.clients.pop(name, None)

    async def close(self) -> None:
        self.closed = True
        clients = tuple(self.clients.values())
        self.clients.clear()
        await asyncio.gather(*(client.close() for client in clients))


class Client:
    """Owns the transport across reconnects and closes it before opening its replacement."""

    def __init__(self, shared: SharedTmux, name: str) -> None:
        self.shared, self.name = shared, name
        self.views: set[View] = set()
        self.control: TmuxAttachment | None = None
        self.reader: asyncio.Task[None] | None = None
        self.changed = asyncio.Event()
        self.finished = False
        self.failure: Exception | None = None
        self.task = asyncio.create_task(self._run())

    async def _terminal(self) -> TerminalInfo | None:
        return next((t for t in await self.shared.place.terminals() if t.name == self.name), None)

    async def _still_live(self, previous: TerminalInfo) -> bool:
        while True:
            try:
                terminal = await self._terminal()
            except PlaceUnreachableError:
                await asyncio.sleep(RETRY)
            else:
                return terminal is not None and terminal.alive and terminal.pid == previous.pid

    async def _run(self) -> None:
        try:
            terminal = await self._terminal()
            if terminal is None:
                return
            dead = await self._follow()
            while not dead and await self._still_live(terminal):
                try:
                    dead = await self._follow()
                except (PlaceUnreachableError, TerminalNotFoundError):
                    await asyncio.sleep(RETRY)
        except Exception as failure:  # noqa: BLE001 - delivered to the users of this client
            self.failure = failure
        finally:
            self.finished = True
            self.changed.set()
            for view in self.views:
                view.updated.set()

    async def _follow(self) -> bool:
        async with self.shared.open_control(self.name) as client:
            position, screen = await client.read_output()
            for view in self.views:
                view.seed(position, screen)
            self.control = client
            self.changed.set()
            self.reader = asyncio.create_task(self._broadcast(client))
            try:
                await self.reader
            except (PlaceUnreachableError, TerminalNotFoundError):
                pass
            except asyncio.CancelledError:
                if self.task.cancelling() or self.control is client:
                    raise
            finally:
                self.control, self.reader = None, None
            return client.pane_dead

    async def _broadcast(self, client: TmuxAttachment) -> None:
        while True:
            position, output = await client.read_output()
            if not output:
                return
            for view in self.views:
                view.append(position, output)

    async def connected(self) -> TmuxAttachment | None:
        while self.control is None and not self.finished:
            self.changed.clear()
            await self.changed.wait()
        if self.failure is not None:
            raise self.failure
        return self.control

    def invalidate(self, client: TmuxAttachment) -> None:
        if client.ended and not client.pane_dead and self.control is client:
            self.control = None
            if self.reader is not None:
                self.reader.cancel()

    async def call[T](self, action: Callable[[TmuxAttachment], Awaitable[T]]) -> T:
        if (client := await self.connected()) is None:
            raise TerminalNotFoundError(self.name)
        try:
            return await action(client)
        finally:
            self.invalidate(client)

    async def close(self) -> None:
        if not self.task.cancelling():
            self.task.cancel()
        cancellation = None
        with anyio.CancelScope(shield=True):
            while not self.task.done():
                try:
                    await asyncio.wait((self.task,))
                except asyncio.CancelledError as failure:
                    cancellation = cancellation or failure
        if cancellation is not None:
            raise cancellation


class View:
    def __init__(self, client: Client) -> None:
        self.client = client
        self.screen: bytes | None = None
        self.capture = True
        self.after = 0
        self.dropped = 0
        self.output: deque[tuple[int, bytes]] = deque()
        self.bytes = 0
        self.updated = asyncio.Event()

    def seed(self, position: int, screen: bytes) -> None:
        self.screen, self.after, self.capture = screen, position, False
        self.dropped = 0
        self.output.clear()
        self.bytes = 0
        self.updated.set()

    def append(self, position: int, output: bytes) -> None:
        if position <= self.after:
            return
        if self.bytes + len(output) > BUFFER:
            self.capture = True
            self.screen = None
            self.output.clear()
            self.bytes = 0
            self.dropped = position
        else:
            self.output.append((position, output))
            self.bytes += len(output)
        self.updated.set()

    async def _fresh_screen(self, control: TmuxAttachment) -> bytes | None:
        try:
            position, screen = await control.capture()
        finally:
            self.client.invalidate(control)
        if self.client.control is not control or self.dropped > position:
            return None
        self.after, self.capture = position, False
        while self.output and self.output[0][0] <= position:
            self.bytes -= len(self.output.popleft()[1])
        return screen

    async def read(self) -> bytes:
        while True:
            if self.screen is not None:
                screen, self.screen = self.screen, None
                return screen
            if self.capture and (control := await self.client.connected()) is not None:
                if self.screen is None:
                    replacement = await self._fresh_screen(control)
                    if replacement is not None:
                        return replacement
                continue
            if self.output:
                _, output = self.output.popleft()
                self.bytes -= len(output)
                return output
            if self.client.finished:
                return b""
            self.updated.clear()
            await self.updated.wait()

    async def read_joined(self) -> bytes:
        return await self.client.call(TmuxAttachment.read_joined)

    async def send(self, data: bytes) -> None:
        await self.client.call(lambda client: client.send(data))

    async def resize(self, width: int, height: int) -> None:
        await self.client.call(lambda client: client.resize(width, height))

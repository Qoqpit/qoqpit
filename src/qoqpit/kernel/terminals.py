"""Terminals through the API: listed, started and ended in every place; watched, typed into
and resized by any client.

A watcher is one connection's view of one terminal. It has an attachment of its own,
read all the time, and keeps what the connection has not yet taken within fixed
budgets: one screen of at most `SCREEN_LIMIT` bytes and at most `OUTPUT_LIMIT` bytes
of output after it. Output that would go past them is dropped together with the rest,
and the watcher is sent the current screen again once its connection can write.
"""

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from weakref import WeakValueDictionary

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import (
    INPUT_UNCERTAIN,
    INVALID_PARAMS,
    NEEDS_WEBSOCKET,
    Caller,
    Namespace,
    NoParams,
    RpcError,
)
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.place_lifecycle import ManagedPlace
from qoqpit.kernel.places import (
    PLACES,
    Attachment,
    InputUncertainError,
    PassiveListing,
    Place,
    PlaceState,
    PlaceUnreachableError,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalRepaint,
    TerminalScreen,
    TerminalSpec,
)
from qoqpit.kernel.session_logins import CarryLogin, start_with_login
from qoqpit.kernel.terminal_wire import (
    Key,
    PlaceEntry,
    StartTerminal,
    TerminalChanged,
    TerminalEntry,
    TerminalInput,
    TerminalList,
    TerminalOutput,
    TerminalRef,
    TerminalResize,
    place_errors,
)

log = logging.getLogger(__name__)

PLACE_WAIT = 5.0
"""Seconds a place has to answer for the list of terminals."""
OUTPUT_LIMIT = 1 << 20
"""Bytes of output one watcher keeps for its connection, at most."""
SCREEN_LIMIT = 2 << 20
"""Bytes of one screen, at most; a larger screen is not sent."""
CHUNK = 64 << 10
"""Bytes of output in one notification, at most; a screen is always sent whole."""
OUTPUT = "kernel.terminals.output"
CHANGED = "kernel.terminals.changed"


class Watcher:
    """One connection's view of one terminal, its output waiting within its budgets."""

    def __init__(self, terminals: "Terminals", connection: Connection, key: Key) -> None:
        self.terminals, self.connection, self.key = terminals, connection, key
        self.screen: bytes | None = None
        self.screen_too_large = False
        self.output = bytearray()
        self.stale = False
        """Output was dropped; the next take attaches again for the current screen."""
        self.ended = False
        self.armed = False
        self.closed = False
        """Unwatched: its marker still in the queue gives nothing, and it never attaches."""
        self.task: asyncio.Task[None] | None = None

    @property
    def held(self) -> int:
        """Bytes kept for the connection."""
        return len(self.screen or b"") + len(self.output)

    def start(self) -> None:
        self.stop()
        self.screen, self.screen_too_large, self.stale = None, False, False
        self.output.clear()
        self.task = asyncio.create_task(self._pump())

    def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            self.task = None

    def close(self) -> None:
        self.closed = True
        self.stop()
        self.screen, self.screen_too_large, self.stale = None, False, False
        self.output.clear()

    async def _pump(self) -> None:
        try:
            place = self.terminals.place(self.key[0])
            while not self.closed and await self._read_attachment(place):
                async with asyncio.timeout(PLACE_WAIT):
                    found = await place.terminals()
                if not self.closed and not any(t.name == self.key[1] and t.alive for t in found):
                    self.terminals.gone(self.key)
                    break
            else:
                return
        except Exception as failure:  # noqa: BLE001 - the watch ends, the terminal may not have
            log.warning("watching %s:%s ended: %r", *self.key, failure)
        self.ended = True
        self._arm()

    async def _read_attachment(self, place: Place) -> bool:
        """Return whether the attachment ended, so the watch can check for a live terminal."""
        try:
            async with place.attach(self.key[1]) as attachment:
                if not (screen := await attachment.read()):
                    return True
                self._keep_screen(screen)
                del screen
                while chunk := await attachment.read():
                    if isinstance(chunk, TerminalScreen):
                        self._keep_screen(chunk)
                    elif isinstance(chunk, TerminalRepaint):
                        self._keep_repaint(chunk)
                    elif not self._keep_output(chunk):
                        return False
                    del chunk
        except TerminalNotFoundError:
            pass
        return True

    def _keep_screen(self, screen: bytes) -> None:
        self.output.clear()
        self.screen_too_large = len(screen) > SCREEN_LIMIT
        self.screen = None if self.screen_too_large else screen
        self._arm()

    def _keep_output(self, chunk: bytes) -> bool:
        if len(self.output) + len(chunk) > OUTPUT_LIMIT:
            self.screen, self.screen_too_large, self.stale = None, False, True
            self.output.clear()
            self._arm()
            return False
        self.output += chunk
        self._arm()
        return True

    def _keep_repaint(self, screen: TerminalRepaint) -> None:
        if len(self.output) + len(screen) <= OUTPUT_LIMIT:
            self._keep_output(screen)
        elif self.screen is None and not self.screen_too_large and len(screen) <= SCREEN_LIMIT:
            self.screen = screen
            self._arm()

    def _arm(self) -> None:
        if not self.armed and not self.closed:
            self.armed = True
            self.connection.send(self)

    def take(self) -> str | None:
        """The next notification for the connection, or None for nothing to send now."""
        self.armed = False
        place, name = self.key
        if self.closed:
            return None
        if (self.screen is not None and not isinstance(self.screen, TerminalRepaint)) or (
            self.screen_too_large
        ):
            message = TerminalOutput(
                place=place,
                name=name,
                data=self.screen or b"",
                screen=self.screen is not None,
                screen_too_large=self.screen_too_large,
            )
            self.screen, self.screen_too_large = None, False
        elif self.output:
            data = bytes(self.output[:CHUNK])
            del self.output[:CHUNK]
            message = TerminalOutput(place=place, name=name, data=data)
        elif isinstance(self.screen, TerminalRepaint):
            message = TerminalOutput(place=place, name=name, data=self.screen[:CHUNK])
            self.screen = TerminalRepaint(self.screen[CHUNK:]) or None
        elif self.stale:
            self.start()
            return None
        elif self.ended:
            self.terminals.unwatch(self.connection, self.key)
            return notification(TerminalOutput(place=place, name=name, data=b"", ended=True))
        else:
            return None
        if self.screen is not None or self.output or self.stale or self.ended:
            self._arm()
        return notification(message)


def notification(output: TerminalOutput) -> str:
    params = output.model_dump(mode="json")
    return json.dumps({"jsonrpc": "2.0", "method": OUTPUT, "params": params})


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

    def close(self, *, retire: bool = False) -> None:
        if retire:
            self.retired = True
            if self.attachment is not None and not self.attachment.done():
                self.attachment.set_exception(TerminalNotFoundError(self.name))
        if self.task is not None:
            self.task.cancel()
        self.task = self.attachment = None


class Terminals:
    def __init__(
        self, contributions: Contributions, changed: Callable[[TerminalChanged], object]
    ) -> None:
        self.contributions = contributions
        self.changed = changed
        self.watchers: dict[Connection, dict[Key, Watcher]] = {}
        self._watch_order: defaultdict[Connection, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._lifecycle: WeakValueDictionary[Key, asyncio.Lock] = WeakValueDictionary()
        self.typists: dict[Key, Typist] = {}
        self._ended: set[Key] = set()  # Names whose end was published since their last start.

    def place(self, id: str) -> Place:
        contribution = self.contributions.of(PLACES).get(id)
        if contribution is None:
            raise RpcError(INVALID_PARAMS, "Unknown place", {"place": id})
        return contribution.implementation

    async def _read_place(self, place: Place) -> tuple[PlaceEntry, list[TerminalEntry]]:
        def listed(
            state: PlaceState, found: Sequence[TerminalInfo] = ()
        ) -> tuple[PlaceEntry, list[TerminalEntry]]:
            entry = PlaceEntry(
                id=place.id,
                name=place.name,
                reachable=state.reachable,
                reason=state.reason if not state.reachable else None,
                machine=place.machine if isinstance(place, ManagedPlace) else None,
            )
            return entry, [TerminalEntry.from_info(place.id, terminal) for terminal in found]

        try:
            async with asyncio.timeout(PLACE_WAIT):
                if isinstance(place, PassiveListing):
                    return listed(*await place.list_known())
                state = await place.state()
                return listed(state, await place.terminals() if state.reachable else ())
        except PlaceUnreachableError as failure:
            return listed(PlaceState(reachable=False, reason=str(failure)))
        except TimeoutError:
            return listed(PlaceState(reachable=False, reason=f"no answer within {PLACE_WAIT:g} s"))
        except Exception as failure:  # noqa: BLE001 - one broken place must not hide the others
            log.warning("place %s failed to list its terminals: %r", place.id, failure)
            return listed(PlaceState(reachable=False, reason=f"failed: {failure}"))

    async def listing(self) -> TerminalList:
        places = sorted(
            (c.implementation for c in self.contributions.of(PLACES).values()),
            key=lambda place: place.id,
        )
        read = await asyncio.gather(*(self._read_place(place) for place in places))
        return TerminalList(
            terminals=[terminal for _, terminals in read for terminal in terminals],
            places=[entry for entry, _ in read],
        )

    async def start_in(
        self, place: Place, spec: TerminalSpec, login: CarryLogin | None
    ) -> TerminalInfo:
        key = (place.id, spec.name)
        async with self._lifecycle.setdefault(key, asyncio.Lock()):
            info = await start_with_login(place, spec, login)
            for connection in tuple(self.watchers):
                self.unwatch(connection, key)
            if typist := self.typists.pop(key, None):
                typist.close(retire=True)
            self._ended.discard(key)
            self.changed(TerminalChanged(place=place.id, name=spec.name, change="started"))
            return info

    async def start(self, params: StartTerminal) -> TerminalEntry:
        place = self.place(params.place)
        spec = TerminalSpec(
            params.name,
            params.command,
            params.folder,
            params.environment,
            params.width,
            params.height,
        )
        with place_errors(params.place, params.name):
            info = await self.start_in(place, spec, None)
        return TerminalEntry.from_info(params.place, info)

    async def end(self, ref: TerminalRef) -> None:
        place = self.place(ref.place)
        key = (ref.place, ref.name)
        async with self._lifecycle.setdefault(key, asyncio.Lock()):
            with place_errors(ref.place, ref.name):
                await place.end(ref.name)
            self.gone(key)

    def gone(self, key: Key) -> None:
        """Forget a terminal that ended, and publish its end once."""
        typist = self.typists.pop(key, None)
        if typist is not None:
            typist.close(retire=True)
        if key not in self._ended:
            self._ended.add(key)
            self.changed(TerminalChanged(place=key[0], name=key[1], change="ended"))

    def _typist(self, ref: TerminalRef) -> Typist:
        key = (ref.place, ref.name)
        if key not in self.typists:
            self.typists[key] = Typist(self.place(ref.place), ref.name)
        return self.typists[key]

    async def send(self, params: TerminalInput) -> None:
        typist = self._typist(TerminalRef(place=params.place, name=params.name))
        with place_errors(params.place, params.name):
            try:
                await typist.do(lambda a: a.send(params.data), repeatable=False)
            except InputUncertainError as failure:
                data = {"place": params.place, "name": params.name, "reason": str(failure)}
                raise RpcError(INPUT_UNCERTAIN, "Input may have arrived in part", data) from None

    async def resize(self, params: TerminalResize) -> None:
        typist = self._typist(TerminalRef(place=params.place, name=params.name))
        with place_errors(params.place, params.name):
            await typist.do(lambda a: a.resize(params.width, params.height), repeatable=True)

    async def watch(self, connection: Connection, ref: TerminalRef) -> None:
        place = self.place(ref.place)
        with place_errors(ref.place, ref.name):
            if ref.name not in [terminal.name for terminal in await place.terminals()]:
                raise TerminalNotFoundError(ref.name)
        if connection.closed.is_set():
            return
        key = (ref.place, ref.name)
        watchers = self.watchers.setdefault(connection, {})
        if key not in watchers:
            watchers[key] = Watcher(self, connection, key)
        watchers[key].start()

    def unwatch(self, connection: Connection, key: Key) -> None:
        watcher = self.watchers.get(connection, {}).pop(key, None)
        if watcher is not None:
            watcher.close()
        if not self.watchers.get(connection, True):
            del self.watchers[connection]

    def disconnect(self, connection: Connection) -> None:
        self._watch_order.pop(connection, None)
        for watcher in self.watchers.pop(connection, {}).values():
            watcher.close()

    def declare(self, kernel: Namespace) -> None:
        kernel.topic(
            "terminals.changed",
            TerminalChanged,
            "A terminal was started or ended through the API, or a watched one is gone; "
            "whether a terminal's command still runs is read with kernel.terminals.list.",
        )
        kernel.notification(
            "terminals.output",
            TerminalOutput,
            "A watched terminal's output, sent to its watchers. The first notification of a "
            "watch, and the first after output was dropped for a client that fell behind, is "
            f"the whole current screen (`screen`), or `screenTooLarge` for a screen over "
            f"{SCREEN_LIMIT} bytes. Output follows as it comes, at most {CHUNK} bytes a "
            f"notification; a watcher keeps at most {OUTPUT_LIMIT} bytes of it for a client "
            "that does not read. `ended` is the last notification.",
        )

        @kernel.method("terminals.list")
        async def list_terminals(_params: NoParams) -> TerminalList:
            """Known terminals and every place, reachable or not and why.

            A disconnected remote place is listed from known information without connecting.
            A place that does not answer within five seconds is listed as unreachable.
            """
            return await self.listing()

        @kernel.method("terminals.start", finish_on_disconnect=True)
        async def start_terminal(params: StartTerminal) -> TerminalEntry:
            """Start a terminal running a command, a program and its arguments."""
            return await self.start(params)

        @kernel.method("terminals.end", finish_on_disconnect=True)
        async def end_terminal(params: TerminalRef) -> None:
            """End a terminal and its command."""
            await self.end(params)

        @kernel.method("terminals.send", finish_on_disconnect=True)
        async def send_input(params: TerminalInput) -> None:
            """Type bytes into a terminal; input from several clients is applied in the
            order it arrives.

            When sending fails on the way, the input may have arrived in part or whole; the
            error says so (-32005) and the input is not sent again.
            """
            await self.send(params)

        @kernel.method("terminals.resize", finish_on_disconnect=True)
        async def resize_terminal(params: TerminalResize) -> None:
            """Resize a terminal; it has the size of the most recent resize, from any client."""
            await self.resize(params)

        @kernel.method("terminals.watch")
        async def watch_terminal(params: TerminalRef, caller: Caller) -> None:
            """Receive a terminal's screen, then its output, as kernel.terminals.output
            notifications (WebSocket only). Watching it again sends the screen again."""
            if caller.connection is None:
                raise RpcError(NEEDS_WEBSOCKET, "Watching a terminal needs the WebSocket")
            async with self._watch_order[caller.connection]:
                await self.watch(caller.connection, params)

        @kernel.method("terminals.unwatch")
        async def unwatch_terminal(params: TerminalRef, caller: Caller) -> None:
            """Stop watching a terminal."""
            if caller.connection is not None:
                async with self._watch_order[caller.connection]:
                    self.unwatch(caller.connection, (params.place, params.name))

    def holdings(self) -> dict[Connection, dict[Key, int]]:
        """Bytes each watcher keeps, by connection and terminal."""
        return {
            connection: {key: watcher.held for key, watcher in watchers.items()}
            for connection, watchers in self.watchers.items()
        }

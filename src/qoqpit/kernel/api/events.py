"""Events: topics, sequence numbers, a bounded history, bounded queues per client."""

import asyncio
import json
import secrets
from collections import deque
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, MethodTable, RpcError

HISTORY = 1000
"""Events kept for clients that reconnect, at most."""

HISTORY_SIZE = 4 * 1024 * 1024
"""Characters of the kept events, at most; older events are dropped first."""

QUEUE = 256
"""Messages waiting for one client; a client with more is disconnected. An event is
serialized once and shared by every queue that holds it, and the events replayed to
a client that reconnects take one place together."""


class Pending(Protocol):
    """A source of messages that keeps its own within a budget, such as a terminal's
    watcher. It holds at most one place in the queue, and `take` gives the next message
    when the client can be written to."""

    def take(self) -> str | None: ...


Outgoing = str | tuple[str, ...] | Pending
"""One message to send, the replayed events to send in order, or a source to take one
from."""

EVENT = "kernel.event"
"""The JSON-RPC notification that carries an event to a subscriber."""


@dataclass(frozen=True)
class Event:
    topic: str
    sequence: int
    notification: str
    """The JSON-RPC notification that carries the event, as sent."""
    device: str | None = None
    """The one device whose subscribers receive the event; None for every subscriber."""

    @classmethod
    def of(cls, topic: str, sequence: int, payload: Any, device: str | None = None) -> "Event":
        params = {"topic": topic, "sequence": sequence, "payload": payload}
        message = {"jsonrpc": "2.0", "method": EVENT, "params": params}
        return cls(topic, sequence, json.dumps(message, separators=(",", ":")), device)

    def reaches(self, connection: "Connection") -> bool:
        return self.topic in connection.topics and self.device in (None, connection.device)


class Connection:
    """The outgoing side of one client: what waits to be written to it."""

    def __init__(self, limit: int = QUEUE) -> None:
        self.queue: asyncio.Queue[Outgoing] = asyncio.Queue(limit)
        self.topics: set[str] = set()
        self.device: str | None = None
        """The device the client named when subscribing, for the events meant for it only."""
        self.closed = asyncio.Event()
        self.reason = ""

    def send(self, message: Outgoing) -> None:
        if self.closed.is_set():
            return
        try:
            self.queue.put_nowait(message)
        except asyncio.QueueFull:
            self.close(f"too slow: {self.queue.maxsize} messages were waiting")

    async def wait_closed(self) -> None:
        await self.closed.wait()

    def close(self, reason: str) -> None:
        self.reason = reason
        self.closed.set()
        while not self.queue.empty():
            self.queue.get_nowait()


class EventHub:
    def __init__(
        self, table: MethodTable, history: int = HISTORY, history_size: int = HISTORY_SIZE
    ) -> None:
        self.table = table
        self.run = secrets.token_hex(8)
        """This run of the kernel; sequence numbers count anew in every run."""
        self.sequence = 0
        self.history: deque[Event] = deque()
        self.history_limits = (history, history_size)
        self._history_size = 0
        self.connections: set[Connection] = set()
        self.listeners: dict[str, list[Callable[[ApiModel], None]]] = {}

    def listen(self, topic: str, listener: Callable[[ApiModel], None]) -> None:
        """Call `listener` in the kernel's process with the payload of every event of the
        topic, as it is published; it must not block."""
        self.listeners.setdefault(topic, []).append(listener)

    def _keep(self, event: Event) -> None:
        self.history.append(event)
        self._history_size += len(event.notification)
        count, size = self.history_limits
        while len(self.history) > count or self._history_size > size:
            self._history_size -= len(self.history.popleft().notification)

    def publish(
        self,
        topic: str,
        payload: ApiModel,
        device: str | None = None,
        to: Collection[Connection] | None = None,
    ) -> Event:
        """Send the event to the topic's subscribers, or with `device` only to those that
        subscribed as that device; the same holds when it is replayed. With `to`, only to
        those of the connections named, and never replayed: it is meant for them now."""
        declared = self.table.topics.get(topic)
        if declared is None or not isinstance(payload, declared.payload):
            raise ValueError(f"{topic} is not a topic declared for {type(payload).__name__}")
        self.sequence += 1
        event = Event.of(topic, self.sequence, payload.model_dump(mode="json"), device)
        if to is None:
            self._keep(event)
        for connection in list(self.connections):
            if event.reaches(connection) and (to is None or connection in to):
                connection.send(event.notification)
            if connection.closed.is_set():
                self.connections.discard(connection)
        for listener in self.listeners.get(topic, ()):
            listener(payload)
        return event

    def subscribe(
        self,
        connection: Connection,
        topics: Iterable[str],
        after: int | None,
        device: str | None = None,
        run: str | None = None,
    ) -> bool:
        """Subscribe, as `device` when given, and replay what came after `after`; True when
        it is gone and the client has to reload instead. `after` counts in the kernel's
        `run` when given, and nothing of another run is replayed."""
        wanted = set(topics)
        unknown = sorted(wanted - self.table.topics.keys())
        if unknown:
            raise RpcError(INVALID_PARAMS, "Unknown topics", {"topics": unknown})
        connection.topics |= wanted
        if device is not None:
            connection.device = device
        reload = False
        if after is not None:
            oldest = self.history[0].sequence if self.history else self.sequence + 1
            other_run = run is not None and run != self.run
            reload = other_run or after > self.sequence or after < oldest - 1
            missed = tuple(
                event.notification
                for event in self.history
                if event.sequence > after and event.topic in wanted and event.reaches(connection)
            )
            if missed and not reload:
                connection.send(missed)
        if not connection.closed.is_set():
            self.connections.add(connection)
        return reload

    def unsubscribe(self, connection: Connection, topics: Iterable[str] | None = None) -> None:
        connection.topics -= connection.topics if topics is None else set(topics)
        if not connection.topics:
            self.connections.discard(connection)

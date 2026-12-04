"""The kernel: its method table, its events and its own methods."""

from importlib.metadata import version
from typing import Any

from pydantic import Field

from qoqpit.kernel.api.events import EventHub
from qoqpit.kernel.api.rpc import answer
from qoqpit.kernel.api.schema import openrpc
from qoqpit.kernel.api.table import (
    API_VERSION,
    NEEDS_WEBSOCKET,
    ApiModel,
    Caller,
    MethodTable,
    NoParams,
    RpcError,
)

NAME = "qoqpit"


class KernelInfo(ApiModel):
    name: str
    version: str
    api_version: str


class Subscribe(ApiModel):
    topics: list[str]
    after: int | None = Field(default=None, ge=0)


class Subscription(ApiModel):
    sequence: int
    reload: bool


class Unsubscribe(ApiModel):
    topics: list[str] | None = None


class Ping(ApiModel):
    message: str = "ping"


class Pinged(ApiModel):
    sequence: int


class Kernel:
    def __init__(self) -> None:
        self.table = MethodTable()
        self.events = EventHub(self.table)
        self.info = KernelInfo(name=NAME, version=version(NAME), api_version=API_VERSION)
        self._declare()

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Call a method in-process, as a client would; raise `RpcError` on an error."""
        request = {"jsonrpc": "2.0", "id": 0, "method": method, "params": params or {}}
        response = await answer(self.table, request, Caller())
        if "error" in response:
            error = response["error"]
            raise RpcError(error["code"], error["message"], error.get("data"))
        return response["result"]

    def _declare(self) -> None:
        kernel, rpc = self.table.namespace("kernel"), self.table.namespace("rpc")
        kernel.topic("ping", Ping, "Published by kernel.ping; for testing clients.")

        @kernel.method("info")
        async def info(params: NoParams) -> KernelInfo:
            """The kernel's name and version, and the API version."""
            return self.info

        @rpc.method("discover")
        async def discover(params: NoParams) -> dict[str, Any]:
            """The OpenRPC description of every method and event topic."""
            return openrpc(self.table)

        @kernel.method("subscribe")
        async def subscribe(params: Subscribe, caller: Caller) -> Subscription:
            """Receive events of the topics as kernel.event notifications (WebSocket only).

            With `after`, the kept events after that sequence number come first; when
            they are no longer kept, `reload` is true and nothing is replayed.
            """
            if caller.connection is None:
                raise RpcError(NEEDS_WEBSOCKET, "Events need the WebSocket")
            reload = self.events.subscribe(caller.connection, params.topics, params.after)
            return Subscription(sequence=self.events.sequence, reload=reload)

        @kernel.method("unsubscribe")
        async def unsubscribe(params: Unsubscribe, caller: Caller) -> None:
            """Stop receiving events of the topics, or of all topics."""
            if caller.connection is not None:
                self.events.unsubscribe(caller.connection, params.topics)

        @kernel.method("ping")
        async def ping(params: Ping) -> Pinged:
            """Publish a kernel.ping event."""
            return Pinged(sequence=self.events.publish("kernel.ping", params).sequence)

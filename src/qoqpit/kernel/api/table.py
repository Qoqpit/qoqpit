"""The method table: every method and event topic of the API, declared once."""

import inspect
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeVar, get_type_hints

import anyio
from anyio.lowlevel import checkpoint_if_cancelled
from pydantic import BaseModel, ConfigDict, TypeAdapter
from pydantic.alias_generators import to_camel

if TYPE_CHECKING:
    from qoqpit.kernel.api.events import Connection

API_VERSION = "v1"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
NEEDS_WEBSOCKET = -32000
REFUSED = -32004
"""Understood, but refused in the current state; the error's data says why, in `reason`."""
INPUT_UNCERTAIN = -32005
"""Terminal input was attempted and may have arrived in part or whole."""

NAMESPACE = re.compile(r"[a-z][a-z0-9-]*")
SHORT_NAME = re.compile(r"[a-z][a-zA-Z0-9]*(\.[a-z][a-zA-Z0-9]*)*")

WITH_CALLER = 2
"""Parameters of a handler that takes the caller after its params."""


class ApiModel(BaseModel):
    """A message of the API: camelCase on the wire, no unknown fields."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        extra="forbid",
        frozen=True,
    )


class NoParams(ApiModel):
    pass


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


@dataclass(frozen=True)
class Caller:
    """Who called a method: a WebSocket connection, or nothing for an HTTP call."""

    connection: "Connection | None" = None


Handler = Callable[..., Awaitable[Any]]
H = TypeVar("H", bound=Handler)


@dataclass(frozen=True)
class Method:
    name: str
    summary: str
    params: type[ApiModel]
    result: TypeAdapter[Any]
    handler: Handler
    wants_caller: bool
    finish_on_disconnect: bool

    async def run(self, params: ApiModel, caller: Caller) -> Any:
        arguments = (params, caller) if self.wants_caller else (params,)
        if self.finish_on_disconnect and caller.connection is not None:
            with anyio.CancelScope(shield=True):
                return await self.handler(*arguments)
        if caller.connection is not None:
            await checkpoint_if_cancelled()
        return await self.handler(*arguments)


@dataclass(frozen=True)
class Topic:
    name: str
    summary: str
    payload: type[ApiModel]


@dataclass(frozen=True)
class Notification:
    """A JSON-RPC notification the kernel sends a client outside events, such as a
    terminal's output to its watchers."""

    name: str
    summary: str
    params: type[ApiModel]


@dataclass
class MethodTable:
    methods: dict[str, Method] = field(default_factory=dict)
    topics: dict[str, Topic] = field(default_factory=dict)
    notifications: dict[str, Notification] = field(default_factory=dict)
    reported_unknown_params: set[str] = field(default_factory=set)

    def namespace(self, owner: str) -> "Namespace":
        """The part of the table that belongs to `owner`: the kernel or one plugin."""
        if not NAMESPACE.fullmatch(owner):
            raise ValueError(f"not a namespace: {owner!r}")
        return Namespace(self, owner)


@dataclass(frozen=True)
class Namespace:
    table: MethodTable
    owner: str

    def _full_name(self, name: str, taken: dict[str, Any]) -> str:
        if not SHORT_NAME.fullmatch(name):
            raise ValueError(f"not a method or topic name: {name!r}")
        full = f"{self.owner}.{name}"
        if full in taken:
            raise ValueError(f"{full} is declared twice")
        return full

    def method(self, name: str, *, finish_on_disconnect: bool = False) -> Callable[[H], H]:
        """Declare `handler` as the method `<owner>.<name>`.

        The handler is `async def f(params: SomeParams) -> Result`, optionally with a
        second parameter `caller: Caller`. Its type hints are the method's types.
        By default a WebSocket disconnect cancels the handler; opt in for a write
        that must finish once accepted.
        """

        def declare(handler: H) -> H:
            full = self._full_name(name, self.table.methods)
            hints = get_type_hints(handler)
            arguments = list(inspect.signature(handler).parameters)
            if not 1 <= len(arguments) <= WITH_CALLER or "return" not in hints:
                raise TypeError(f"{full}: the handler needs typed params and result")
            params = hints.get(arguments[0])
            if not (isinstance(params, type) and issubclass(params, ApiModel)):
                raise TypeError(f"{full}: the params type must be an ApiModel")
            wants_caller = len(arguments) == WITH_CALLER
            if wants_caller and hints.get(arguments[1]) is not Caller:
                raise TypeError(f"{full}: the second parameter must be a Caller")
            summary = (inspect.getdoc(handler) or "").split("\n\n")[0].replace("\n", " ")
            self.table.methods[full] = Method(
                full,
                summary,
                params,
                TypeAdapter(hints["return"]),
                handler,
                wants_caller,
                finish_on_disconnect,
            )
            return handler

        return declare

    def topic(self, name: str, payload: type[ApiModel], summary: str) -> Topic:
        """Declare the event topic `<owner>.<name>`, whose events carry `payload`."""
        topic = Topic(self._full_name(name, self.table.topics), summary, payload)
        self.table.topics[topic.name] = topic
        return topic

    def notification(self, name: str, params: type[ApiModel], summary: str) -> Notification:
        """Declare the notification `<owner>.<name>`, sent to clients with `params`."""
        full = self._full_name(name, {**self.table.methods, **self.table.notifications})
        notification = Notification(full, summary, params)
        self.table.notifications[full] = notification
        return notification

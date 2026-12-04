"""The API over HTTP and the WebSocket, for the kernel's own page and local clients."""

import contextlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from functools import partial

import anyio
from anyio.abc import TaskGroup
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketClose

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.rpc import answer_text
from qoqpit.kernel.api.table import API_VERSION, Caller
from qoqpit.kernel.core import Kernel

log = logging.getLogger(__name__)

HTTP_PATH = f"/api/{API_VERSION}"
WEBSOCKET_PATH = f"/api/{API_VERSION}/ws"
POLICY_VIOLATION = 1008
CLOSE_WAIT = 5
"""Seconds a client cut off for being slow has to take the close frame with the reason."""


def page_origins(port: int) -> frozenset[str]:
    return frozenset({f"http://127.0.0.1:{port}", f"http://localhost:{port}"})


class SameOrigin:
    """Refuse browser requests and WebSocket handshakes from any page but the kernel's.

    Requests without an `Origin` come from programs, not pages, and are let in.
    """

    def __init__(self, app: ASGIApp, origins: Iterable[str]) -> None:
        self.app = app
        self.origins = frozenset(origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            origin = Headers(scope=scope).get("origin")
            if origin is not None and origin not in self.origins:
                refusal: ASGIApp
                if scope["type"] == "http":
                    refusal = PlainTextResponse("Foreign origin refused", status_code=403)
                else:
                    refusal = WebSocketClose(POLICY_VIOLATION, "Foreign origin refused")
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


async def _read(kernel: Kernel, websocket: WebSocket, connection: Connection) -> None:
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return
        text = message.get("text") or message.get("bytes") or ""
        reply = await answer_text(kernel.table, text, Caller(connection))
        if reply is not None:
            connection.send(json.dumps(reply))


async def _write(websocket: WebSocket, connection: Connection) -> None:
    while True:
        outgoing = await connection.queue.get()
        if isinstance(outgoing, str):
            texts: tuple[str, ...] = (outgoing,)
        elif isinstance(outgoing, tuple):
            texts = outgoing
        else:
            taken = outgoing.take()
            texts = () if taken is None else (taken,)
        for text in texts:
            await websocket.send_text(text)


async def _until_done(part: Callable[[], Awaitable[None]], tasks: TaskGroup) -> None:
    try:
        await part()
    except Exception as error:  # noqa: BLE001 - a broken connection ends that connection only
        log.warning("WebSocket connection ended: %r", error)
    finally:
        tasks.cancel_scope.cancel()


async def _connect(kernel: Kernel, websocket: WebSocket) -> None:
    await websocket.accept()
    connection = Connection()
    parts: tuple[Callable[[], Awaitable[None]], ...] = (
        partial(_read, kernel, websocket, connection),
        partial(_write, websocket, connection),
        connection.wait_closed,
    )
    try:
        async with anyio.create_task_group() as tasks:
            for part in parts:
                tasks.start_soon(_until_done, part, tasks)
    finally:
        kernel.events.unsubscribe(connection)
        kernel.terminals.disconnect(connection)
    if connection.reason:
        with anyio.move_on_after(CLOSE_WAIT), contextlib.suppress(Exception):
            await websocket.close(POLICY_VIOLATION, connection.reason)


def create_app(kernel: Kernel, port: int) -> Starlette:
    async def call(request: Request) -> Response:
        reply = await answer_text(kernel.table, await request.body(), Caller())
        return Response(status_code=204) if reply is None else JSONResponse(reply)

    async def connect(websocket: WebSocket) -> None:
        await _connect(kernel, websocket)

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        async with kernel.running():
            yield

    return Starlette(
        lifespan=lifespan,
        routes=[
            Route(HTTP_PATH, call, methods=["POST"]),
            WebSocketRoute(WEBSOCKET_PATH, connect),
        ],
        middleware=[Middleware(SameOrigin, origins=page_origins(port))],
    )

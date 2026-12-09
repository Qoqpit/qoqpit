"""The API over HTTP and the WebSocket, for the kernel's page and other clients."""

import contextlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from functools import partial
from importlib.resources import files
from ipaddress import IPv4Address, IPv6Address, ip_address
from pathlib import Path, PurePosixPath
from typing import Any

import anyio
from anyio.abc import TaskGroup
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketClose

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.rpc import Response as RpcResponse
from qoqpit.kernel.api.rpc import answer_request, answer_text, error_response, parse_text
from qoqpit.kernel.api.screen_files import screen_files
from qoqpit.kernel.api.table import API_VERSION, Caller, MethodTable, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.screens import CLIENT, FILES

log = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"
HTTP_PORT = 80
HTTP_PATH = f"/api/{API_VERSION}"
WEBSOCKET_PATH = f"/api/{API_VERSION}/ws"
POLICY_VIOLATION = 1008
CLOSE_WAIT = 5
"""Seconds a client cut off for being slow has to take the close frame with the reason."""
MAX_IN_FLIGHT = 32
"""Requests one WebSocket can run at once, counting each request in a batch."""

PAGE = Path(str(files("qoqpit") / "page"))
"""The page's static files; the kernel serves them and imports nothing of the page."""
CLIENT_FILE = PAGE / CLIENT.removeprefix("/")
"""The client module, which the kernel also puts into each screen's entry."""
VOICE_SERVICES = (
    "https://api.elevenlabs.io",
    "https://api.deepinfra.com",
    "https://api.groq.com",
)
"""The cloud voice services the page reaches itself with this device's key (voice-cloud.js),
which read aloud and write down when chosen in Settings → Voice."""
PAGE_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "style-src-elem 'self' 'unsafe-inline'; style-src-attr 'unsafe-inline'; "
    f"img-src 'self' data:; connect-src 'self' {' '.join(VOICE_SERVICES)}; "
    "media-src 'self' blob: data:; frame-src 'self' blob:; worker-src 'self'; "
    "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
"""The page loads its own files, frames the plugins' screens and a session's PDF, which it
hands the browser's own viewer as a `blob:` address, and reaches the kernel's API and the
cloud voice services only. It plays the recordings a voice engine reads aloud as `blob:`
addresses, and a moment of silence as a `data:` one. Its workers and its manifest, which
lets a telephone keep the page on its home screen as an app, are its own files too.
The terminal view needs inline styles, which xterm.js writes as it draws: `<style>`
elements for its cells and the colours of its theme (`style-src-elem`), and a `style`
attribute on every cell drawn in a 24-bit colour (`style-src-attr`). Scripts and
connections stay the page's own."""
OPAQUE = "null"
"""The origin a sandboxed frame, such as a plugin's screen, sends."""
PAGE_SUFFIXES = frozenset({".html", ".css", ".js", ".svg", ".png", ".webmanifest"})
MANIFEST_TYPE = "application/manifest+json"
"""What the page's web app manifest is served as, which not every system names."""


def _native_address(host: str) -> IPv4Address | IPv6Address:
    address = ip_address(host)
    if address.is_unspecified:
        return IPv6Address("::1") if isinstance(address, IPv6Address) else IPv4Address(LOOPBACK)
    return address


def _screen_read(scope: Scope) -> bool:
    path: str = scope["path"]
    return (
        scope["type"] == "http"
        and scope["method"] in ("GET", "HEAD")
        and (path.startswith(FILES) or path == CLIENT)
    )


class SameOrigin:
    """Refuse browser requests and WebSocket handshakes from any page but the kernel's.

    Requests without an `Origin` come from programs, not pages, and are let in. A screen
    in its sandboxed frame has no origin of its own (`null`): it may read the screens'
    static files and the client module, and reaches nothing else, the API included.
    """

    def __init__(self, app: ASGIApp, origins: Iterable[str]) -> None:
        self.app = app
        self.origins = frozenset(origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            origin = Headers(scope=scope).get("origin")
            if origin == OPAQUE and _screen_read(scope):
                await self.app(scope, receive, partial(_shared_with_screens, send))
                return
            if origin is not None and origin not in self.origins:
                refusal: ASGIApp
                if scope["type"] == "http":
                    refusal = PlainTextResponse("Foreign origin refused", status_code=403)
                else:
                    refusal = WebSocketClose(POLICY_VIOLATION, "Foreign origin refused")
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


async def _shared_with_screens(send: Send, message: Message) -> None:
    if message["type"] == "http.response.start":
        headers = [*message.get("headers", []), (b"access-control-allow-origin", OPAQUE.encode())]
        message = {**message, "headers": headers}
    await send(message)


class PageFiles:
    """The page's static files, with a policy that keeps the page to them and the API.
    The folder's Python files are not the page's and are not served."""

    def __init__(self, folder: Path) -> None:
        self.files = StaticFiles(directory=folder, html=True)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = PurePosixPath(scope["path"])
        if path.suffix not in PAGE_SUFFIXES and not scope["path"].endswith("/"):
            await PlainTextResponse("Not Found", status_code=404)(scope, receive, send)
            return

        async def send_with_policy(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", [])]
                if path.suffix == ".webmanifest":
                    headers = [(k, v) for k, v in headers if k.lower() != b"content-type"]
                    headers.append((b"content-type", MANIFEST_TYPE.encode()))
                headers.append((b"content-security-policy", PAGE_POLICY.encode()))
                headers.append((b"cache-control", b"no-cache"))
                message = {**message, "headers": headers}
            await send(message)

        await self.files(scope, receive, send_with_policy)


class Batch:
    """Keep member replies in request order and send the batch once all are ready."""

    def __init__(self, count: int, send: Callable[[object], None]) -> None:
        self.pending = count
        self.replies: list[RpcResponse | None] = [None] * count
        self.send = send

    def replied(self, index: int, reply: RpcResponse | None) -> None:
        self.replies[index] = reply
        self.pending -= 1
        if not self.pending:
            self.send([reply for reply in self.replies if reply is not None] or None)


class Requests:
    """Dispatch in receive order without waiting for any handler to finish."""

    def __init__(self, table: MethodTable, connection: Connection, tasks: TaskGroup) -> None:
        self.table, self.connection, self.tasks = table, connection, tasks
        self.active = 0

    def send(self, reply: object) -> None:
        if reply is not None and not self.connection.closed.is_set():
            self.connection.send(json.dumps(reply))

    def receive(self, text: str | bytes) -> None:
        try:
            message = parse_text(text)
        except RpcError as error:
            self.send(error_response(None, error))
            return
        count = len(message) if isinstance(message, list) else 1
        if self.active + count > MAX_IN_FLIGHT:
            self.connection.close(f"too many requests in flight (limit {MAX_IN_FLIGHT})")
            return
        self.active += count
        if isinstance(message, list):
            batch = Batch(count, self.send)
            for index, request in enumerate(message):
                self.tasks.start_soon(self.run, request, partial(batch.replied, index))
        else:
            self.tasks.start_soon(self.run, message, self.send)

    async def run(self, request: Any, replied: Callable[[RpcResponse | None], None]) -> None:
        try:
            replied(await answer_request(self.table, request, Caller(self.connection)))
        finally:
            self.active -= 1


async def _read(websocket: WebSocket, requests: Requests) -> None:
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect" or requests.connection.closed.is_set():
            return
        requests.receive(message.get("text") or message.get("bytes") or "")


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
    async with anyio.create_task_group() as calls:
        requests = Requests(kernel.table, connection, calls)
        parts: tuple[Callable[[], Awaitable[None]], ...] = (
            partial(_read, websocket, requests),
            partial(_write, websocket, connection),
            connection.wait_closed,
        )
        try:
            async with anyio.create_task_group() as socket:
                for part in parts:
                    socket.start_soon(_until_done, part, socket)
        finally:
            connection.close(connection.reason)
            calls.cancel_scope.cancel()
            kernel.events.unsubscribe(connection)
            kernel.terminals.disconnect(connection)
            if connection.reason:
                with anyio.move_on_after(CLOSE_WAIT, shield=True), contextlib.suppress(Exception):
                    await websocket.close(POLICY_VIOLATION, connection.reason)


def create_app(
    kernel: Kernel, port: int, *, host: str = LOOPBACK, browser_origin: str | None = None
) -> Starlette:
    address = _native_address(host)
    authority = f"[{address}]" if isinstance(address, IPv6Address) else str(address)
    kernel.messages.address = f"http://{authority}:{port}{HTTP_PATH}"
    suffix = "" if port == HTTP_PORT else f":{port}"
    native_origin = f"http://{authority}{suffix}"
    local_origins = frozenset({native_origin}) if address.is_loopback else frozenset()
    if authority in (LOOPBACK, "[::1]"):
        local_origins |= {f"http://localhost{suffix}"}
    origins = local_origins if browser_origin is None else local_origins | {browser_origin}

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
            Route(
                FILES + "{plugin}/{path:path}",
                screen_files(kernel.plugins, local_origins, browser_origin, CLIENT_FILE),
                methods=["GET", "HEAD"],
            ),
            Mount("/", PageFiles(PAGE)),
        ],
        middleware=[Middleware(SameOrigin, origins=origins)],
    )

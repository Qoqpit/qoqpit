"""Synthetic configurations of the endpoint source, and endpoints on the loopback
interface for its check, for tests."""

import json
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from qoqpit.kernel.core import Kernel

KEY = "synthetic-key-0123456789"


class NotFound(BaseHTTPRequestHandler):
    """Answers every request with 404, as an API's root often does."""

    def do_GET(self) -> None:
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the name is http.server's
        del format, args


@contextmanager
def answering_endpoint() -> Iterator[str]:
    """The address of an endpoint that answers, until the context ends."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), NotFound)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/synthetic/v1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


MODELS = [
    {"id": "stand-in-large", "display_name": "Stand-in large"},
    {"id": "stand-in-small", "display_name": "Stand-in small"},
]


class Listing(BaseHTTPRequestHandler):
    """Lists `MODELS` at any path ending in /models to a request with `KEY`, as a Bearer
    token or as x-api-key, and refuses any other with 401."""

    def do_GET(self) -> None:
        given = str(self.headers.get("x-api-key") or self.headers.get("Authorization", ""))
        if not self.path.endswith("/models"):
            status, body = 404, b""
        elif given.removeprefix("Bearer ") != KEY:
            status, body = 401, b'{"error": "invalid key"}'
        else:
            status, body = 200, json.dumps({"data": MODELS}).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the name is http.server's
        del format, args


@contextmanager
def listing_endpoint() -> Iterator[str]:
    """The address of an endpoint that lists its models to the key, until the context ends."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Listing)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@contextmanager
def silent_endpoint() -> Iterator[str]:
    """The address of an endpoint that takes connections and never answers."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield f"http://127.0.0.1:{server.getsockname()[1]}/v1"


def closed_address() -> str:
    """The address of a port nothing listens on."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    return f"http://127.0.0.1:{port}/v1"


async def configure_endpoint(
    kernel: Kernel, address: str, harnesses: str = "fake", models: str = ""
) -> None:
    values = {
        "address": address,
        "key": KEY,
        "harnesses": harnesses,
        "addressVariable": "QOQPIT_TEST_ADDRESS",
        "keyVariable": "QOQPIT_TEST_KEY",
        "models": models,
    }
    for name, value in values.items():
        await kernel.call("kernel.settings.set", {"key": f"endpoint-source.{name}", "value": value})

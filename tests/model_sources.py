"""Synthetic configurations of the endpoint source, and endpoints on the loopback
interface for its check, for tests."""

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

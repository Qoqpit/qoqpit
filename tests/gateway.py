"""An authenticating proxy in front of a kernel, as Ona's gateway is in front of a shared
port: a request passes only with the gateway's cookie, any other is answered 401 without
reaching the kernel. The cookie is `SameSite=Lax` in the browser, so the page's own requests
carry it and a sandboxed frame's do not. Every request is a connection of its own, so that
none passes on a connection another request opened."""

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field

COOKIE = "gateway-session"
SIGNED_IN = "synthetic-gateway-sign-in"
REFUSAL = b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
HOP = frozenset({"connection", "keep-alive", "proxy-connection"})


@dataclass
class Gateway:
    port: int
    kernel: int
    passed: list[str] = field(default_factory=list)
    """The paths of the requests let through, in order."""
    refused: list[str] = field(default_factory=list)
    """The paths of the requests answered 401."""

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self.port}/"


def _signed_in(headers: list[tuple[str, str]]) -> bool:
    cookies = [
        part.strip() for name, value in headers if name == "cookie" for part in value.split(";")
    ]
    return f"{COOKIE}={SIGNED_IN}" in cookies


async def _pipe(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
    try:
        while data := await source.read(65536):
            target.write(data)
            await target.drain()
    except OSError:
        pass
    finally:
        target.close()


async def _serve(gate: Gateway, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        writer.close()
        return
    first, *lines = head.decode("latin-1").removesuffix("\r\n\r\n").split("\r\n")
    headers = [
        (name.strip().lower(), value.strip())
        for name, _, value in (line.partition(":") for line in lines)
    ]
    path = first.split(" ")[1]
    if not _signed_in(headers):
        gate.refused.append(path)
        writer.write(REFUSAL)
        with suppress(OSError):
            await writer.drain()
        writer.close()
        return
    gate.passed.append(path)
    if not any(name == "upgrade" for name, _ in headers):
        kept = [line for line, (name, _) in zip(lines, headers, strict=True) if name not in HOP]
        head = "\r\n".join([first, *kept, "Connection: close", "", ""]).encode("latin-1")
    upstream, kernel = await asyncio.open_connection("127.0.0.1", gate.kernel)
    kernel.write(head)
    await asyncio.gather(_pipe(reader, kernel), _pipe(upstream, writer))


@contextmanager
def gateway(port: int, kernel: int) -> Iterator[Gateway]:
    """Serve the gateway on `port`, in front of the kernel on `kernel`, until the context
    ends."""
    gate = Gateway(port, kernel)
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def run() -> None:
        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await _serve(gate, reader, writer)

        asyncio.set_event_loop(loop)
        server = loop.run_until_complete(asyncio.start_server(serve, "127.0.0.1", port))
        ready.set()
        loop.run_forever()
        server.close()
        tasks = asyncio.all_tasks(loop)
        for task in tasks:
            task.cancel()
        loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
        loop.close()

    runner = threading.Thread(target=run, daemon=True)
    runner.start()
    assert ready.wait(10), "the gateway did not start"
    try:
        yield gate
    finally:
        loop.call_soon_threadsafe(loop.stop)
        runner.join(timeout=10)

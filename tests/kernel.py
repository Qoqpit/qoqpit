"""Running the kernel as a separate process, the way a person starts it."""

import base64
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

QOQPIT = Path(sys.executable).with_name("qoqpit")


@dataclass
class Kernel:
    process: subprocess.Popen[bytes]
    port: int
    home: Path
    data: Path
    log: Path
    """Where the kernel's standard output and error go."""

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Call a method over HTTP and return its whole JSON-RPC response."""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/v1",
            data=body.encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as reply:
            return json.load(reply)

    def memory(self) -> int:
        """The kernel's resident memory in bytes (Linux)."""
        status = Path(f"/proc/{self.process.pid}/status").read_text()
        line = next(line for line in status.splitlines() if line.startswith("VmRSS:"))
        return int(line.split()[1]) * 1024

    def stop(self, signum: int = signal.SIGTERM) -> int:
        self.process.send_signal(signum)
        return self.process.wait(timeout=10)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def wait_until_listening(kernel: Kernel) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if kernel.process.poll() is not None:
            raise RuntimeError(f"the kernel exited with {kernel.process.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", kernel.port), timeout=1):
                return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError("the kernel did not start listening")


class StartKernel(Protocol):
    def __call__(
        self, *arguments: str, data_variable: bool = True, port_variable: bool = False
    ) -> Kernel: ...


class SilentWebSocket:
    """A WebSocket client that sends but never reads, with a small receive buffer."""

    def __init__(self, port: int) -> None:
        self.socket = socket.socket()
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        self.socket.connect(("127.0.0.1", port))
        key = base64.b64encode(os.urandom(16)).decode()
        self.socket.sendall(
            f"GET /api/v1/ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += self.socket.recv(1)
        assert head.startswith(b"HTTP/1.1 101 ")

    def send(self, message: Any) -> None:
        payload, mask = json.dumps(message).encode(), os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.socket.sendall(b"\x81\xfe" + struct.pack(">H", len(payload)) + mask + masked)

    def read_until(self, end: bytes) -> bytes:
        """Everything received up to `end`, or up to the connection's end."""
        self.socket.settimeout(10)
        received = b""
        while not received.endswith(end) and (chunk := self.socket.recv(1 << 20)):
            received += chunk
        self.socket.close()
        return received

"""Running the kernel as a separate process, the way a person starts it."""

import json
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

QOQPIT = Path(sys.executable).with_name("qoqpit")
FETCH_BAD_PORTS = frozenset(
    {
        0,
        1,
        7,
        9,
        11,
        13,
        15,
        17,
        19,
        20,
        21,
        22,
        23,
        25,
        37,
        42,
        43,
        53,
        69,
        77,
        79,
        87,
        95,
        101,
        102,
        103,
        104,
        109,
        110,
        111,
        113,
        115,
        117,
        119,
        123,
        135,
        137,
        139,
        143,
        161,
        179,
        389,
        427,
        465,
        512,
        513,
        514,
        515,
        526,
        530,
        531,
        532,
        540,
        548,
        554,
        556,
        563,
        587,
        601,
        636,
        989,
        990,
        993,
        995,
        1719,
        1720,
        1723,
        2049,
        3659,
        4045,
        4190,
        5060,
        5061,
        6000,
        6566,
        6665,
        6666,
        6667,
        6668,
        6669,
        6679,
        6697,
        10080,
    }
)
"""Ports blocked by the Fetch standard: https://fetch.spec.whatwg.org/#port-blocking."""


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

    def stop(self, signum: int = signal.SIGTERM) -> int:
        self.process.send_signal(signum)
        return self.process.wait(timeout=10)


@contextmanager
def free_listener() -> Iterator[tuple[socket.socket, int]]:
    """Keep the browser-safe loopback listener open for the caller."""
    while True:
        with socket.create_server(("127.0.0.1", 0)) as listener:
            port: int = listener.getsockname()[1]
            if port not in FETCH_BAD_PORTS:
                yield listener, port
                return


def free_port() -> int:
    with free_listener() as (_, port):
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
        self,
        *arguments: str,
        data_variable: bool = True,
        port_variable: bool = False,
        wait: bool = True,
        command: Sequence[str] = (str(QOQPIT),),
    ) -> Kernel: ...

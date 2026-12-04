"""Running the kernel as a separate process, the way a person starts it."""

import json
import signal
import socket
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

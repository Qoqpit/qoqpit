"""Running the kernel: one process, listening on the loopback interface only."""

import signal
import sys
from pathlib import Path
from types import FrameType

import uvicorn

from qoqpit.kernel.api.web import create_app
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data_format import startup_data

HOST = "127.0.0.1"


def _exit_cleanly(_signum: int, _frame: FrameType | None) -> None:
    sys.exit(0)


def kernel_server(kernel: Kernel, port: int) -> uvicorn.Server:
    """The server of `kernel` on `port`, not yet started."""
    return uvicorn.Server(uvicorn.Config(create_app(kernel, port), host=HOST, port=port))


def serve(port: int, data: Path) -> None:
    """Serve the kernel until Ctrl+C or SIGTERM, keeping its data in `data`."""
    with startup_data(data):
        server = kernel_server(Kernel(data), port)
        # Uvicorn shuts down gracefully, then raises the signal again; this handler turns
        # that SIGTERM into a normal exit instead of the default kill.
        previous = signal.signal(signal.SIGTERM, _exit_cleanly)
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        finally:
            signal.signal(signal.SIGTERM, previous)

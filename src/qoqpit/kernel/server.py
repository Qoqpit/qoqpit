"""Running the kernel: one process, listening on the loopback interface only."""

import signal
import sys
from functools import partial
from pathlib import Path
from types import FrameType

import uvicorn

from qoqpit.kernel.api.web import create_app
from qoqpit.kernel.copy_destinations import COPY_DESTINATIONS, CopyDestination, CopyError
from qoqpit.kernel.copy_encryption import CopyPassphrase
from qoqpit.kernel.copy_restore import restore_data
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data_format import startup_data
from qoqpit.kernel.plugins import BUILT_IN, Plugins

HOST = "127.0.0.1"


def _exit_cleanly(_signum: int, _frame: FrameType | None) -> None:
    sys.exit(0)


def kernel_server(kernel: Kernel, port: int) -> uvicorn.Server:
    """The server of `kernel` on `port`, not yet started."""
    return uvicorn.Server(uvicorn.Config(create_app(kernel, port), host=HOST, port=port))


async def _restore_destination() -> CopyDestination:
    startup = Kernel()
    startup.plugins = Plugins(startup, [(BUILT_IN, True)], only={"git-copy"})
    await startup.start()
    available = startup.contributions.of(COPY_DESTINATIONS)
    if len(available) != 1:
        raise CopyError("The built-in Git copy destination could not be loaded.")
    return next(iter(available.values())).implementation


def serve(
    port: int,
    data: Path,
    *,
    restore_from: str | None = None,
    passphrase: CopyPassphrase | None = None,
) -> None:
    """Serve the kernel until Ctrl+C or SIGTERM, keeping its data in `data`."""
    password = passphrase or CopyPassphrase()
    before_migration = partial(restore_data, data, restore_from, _restore_destination, password)
    with startup_data(data, before_migration=before_migration):
        kernel = Kernel(data)
        kernel.copies.passphrase = password.value
        server = kernel_server(kernel, port)
        # Uvicorn shuts down gracefully, then raises the signal again; this handler turns
        # that SIGTERM into a normal exit instead of the default kill.
        previous = signal.signal(signal.SIGTERM, _exit_cleanly)
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        finally:
            signal.signal(signal.SIGTERM, previous)

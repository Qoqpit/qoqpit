"""Running the kernel: one process, listening on loopback by default."""

import os
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import FrameType
from typing import Any

import uvicorn
from starlette.applications import Starlette
from uvicorn.config import LOGGING_CONFIG

from qoqpit.kernel.api.web import LOOPBACK, create_app
from qoqpit.kernel.copy_destinations import COPY_DESTINATIONS, CopyDestination, CopyError
from qoqpit.kernel.copy_encryption import CopyPassphrase
from qoqpit.kernel.copy_restore import restore_data
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data_format import startup_data
from qoqpit.kernel.plugins import BUILT_IN, Plugins

HOST = LOOPBACK
LOGGING: dict[str, Any] = {
    **LOGGING_CONFIG,
    "formatters": {
        **LOGGING_CONFIG["formatters"],
        "kernel": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        **LOGGING_CONFIG["handlers"],
        "kernel": {
            "formatter": "kernel",
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
        },
    },
    "loggers": {
        **LOGGING_CONFIG["loggers"],
        "qoqpit": {"handlers": ["kernel"], "level": "INFO", "propagate": False},
    },
}
"""Uvicorn's own logging, and the kernel's from INFO up with the time, on standard error."""


@dataclass(frozen=True)
class ServeAddress:
    port: int
    host: str = HOST
    browser_origin: str | None = None


def restart_command(arguments: list[str]) -> list[str]:
    """The command this process was started with, without `--restore-from`: what it
    restored is in the data folder already."""
    command: list[str] = []
    skip = False
    for argument in arguments:
        if not skip and argument != "--restore-from" and not argument.startswith("--restore-from="):
            command.append(argument)
        skip = argument == "--restore-from"
    return command


def _exit_cleanly(_signum: int, _frame: FrameType | None) -> None:
    sys.exit(0)


def kernel_server(
    kernel: Kernel | Callable[[], Kernel],
    port: int,
    *,
    host: str = HOST,
    browser_origin: str | None = None,
) -> uvicorn.Server:
    """The server of `kernel` on `port`, building the app at startup."""

    def app() -> Starlette:
        instance = kernel() if callable(kernel) else kernel
        return create_app(instance, port, host=host, browser_origin=browser_origin)

    config = uvicorn.Config(
        app, host=host, port=port, proxy_headers=False, factory=True, log_config=LOGGING
    )
    return uvicorn.Server(config)


async def _restore_destination() -> CopyDestination:
    startup = Kernel()
    startup.plugins = Plugins(startup, [(BUILT_IN, True)], only={"git-copy"})
    await startup.start()
    available = startup.contributions.of(COPY_DESTINATIONS)
    if len(available) != 1:
        raise CopyError("The built-in Git copy destination could not be loaded.")
    return next(iter(available.values())).implementation


def serve(
    address: ServeAddress,
    data: Path,
    *,
    restore_from: str | None = None,
    passphrase: CopyPassphrase | None = None,
) -> None:
    """Serve the kernel until Ctrl+C or SIGTERM, keeping its data in `data`."""
    password = passphrase or CopyPassphrase()
    before_migration = partial(restore_data, data, restore_from, _restore_destination, password)

    again = False

    def stop_to_restart() -> None:
        nonlocal again
        again = True
        server.should_exit = True

    def open_kernel() -> Kernel:
        kernel = Kernel(data)
        kernel.restart.stop = stop_to_restart
        kernel.copies.passphrase = password.value
        return kernel

    server = kernel_server(
        open_kernel, address.port, host=address.host, browser_origin=address.browser_origin
    )
    with (
        server.config.bind_socket() as listener,
        startup_data(data, before_migration=before_migration),
    ):
        # Uvicorn shuts down gracefully, then raises the signal again; this handler turns
        # that SIGTERM into a normal exit instead of the default kill.
        previous = signal.signal(signal.SIGTERM, _exit_cleanly)
        try:
            server.run(sockets=[listener])
        except KeyboardInterrupt:
            pass
        finally:
            signal.signal(signal.SIGTERM, previous)
    if again:
        # Why: the same process, so whatever started the kernel (launchd, a terminal) keeps it.
        command = [sys.executable, *restart_command(sys.orig_argv[1:])]
        os.execv(sys.executable, command)  # noqa: S606  Why: this kernel's own command.

"""The `qoqpit` command."""

import argparse
import asyncio
import json
import os
import sys
import warnings
from collections.abc import Sequence
from getpass import GetPassWarning, getpass
from importlib.metadata import version

from qoqpit.kernel.api.schema import openrpc
from qoqpit.kernel.copy_destinations import CopyError
from qoqpit.kernel.copy_encryption import CopyPassphrase
from qoqpit.kernel.core import NAME, Kernel
from qoqpit.kernel.data import data_dir
from qoqpit.kernel.data_format import DataFormatError
from qoqpit.kernel.data_lock import DataFolderInUseError
from qoqpit.kernel.server import serve

PORT_VARIABLE = "QOQPIT_PORT"
DEFAULT_PORT = 7800
MAX_PORT = 65535


def _port(text: str) -> int:
    try:
        port = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a port number: {text!r}") from None
    if not 1 <= port <= MAX_PORT:
        raise argparse.ArgumentTypeError(f"port out of range: {port}")
    return port


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qoqpit", description=__doc__)
    parser.add_argument("--version", action="version", version=version(NAME))
    commands = parser.add_subparsers(dest="command", required=True)
    serve_command = commands.add_parser("serve", help="start the kernel on 127.0.0.1")
    serve_command.add_argument(
        "--port",
        type=_port,
        help=f"port to listen on (default: ${PORT_VARIABLE}, else {DEFAULT_PORT})",
    )
    serve_command.add_argument(
        "--restore-from", help="restore into an empty data folder from a private Git repository"
    )
    serve_command.add_argument(
        "--copy-passphrase-stdin",
        action="store_true",
        help="read the copy passphrase from standard input with terminal echo disabled",
    )
    commands.add_parser("schema", help="print the API's OpenRPC description")
    return parser


def _terminal_passphrase() -> bytes | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            text = getpass("Copy passphrase (empty to skip): ")
    except EOFError:
        return None
    except GetPassWarning:
        raise CopyError(
            "The terminal could not hide the passphrase. Use redirected input."
        ) from None
    return text.encode() or None


def _passphrase(*, read_now: bool) -> CopyPassphrase:
    if read_now:
        value = (
            _terminal_passphrase()
            if sys.stdin.isatty()
            else sys.stdin.buffer.readline().removesuffix(b"\n").removesuffix(b"\r") or None
        )
        return CopyPassphrase(value)
    return CopyPassphrase(prompt=_terminal_passphrase if sys.stdin.isatty() else None)


async def started_kernel() -> Kernel:
    """The kernel with the built-in plugins only, whose API is the published one."""
    kernel = Kernel()
    await kernel.start()
    return kernel


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    arguments = parser.parse_args(argv)
    if arguments.command == "schema":
        schema = openrpc(asyncio.run(started_kernel()).table)
        sys.stdout.write(json.dumps(schema, indent=2, sort_keys=True) + "\n")
        return 0
    port: int | None = arguments.port
    if port is None:
        from_environment = os.environ.get(PORT_VARIABLE)
        try:
            port = _port(from_environment) if from_environment else DEFAULT_PORT
        except argparse.ArgumentTypeError as error:
            parser.error(f"{PORT_VARIABLE}: {error}")
    try:
        serve(
            port,
            data_dir(),
            restore_from=arguments.restore_from,
            passphrase=_passphrase(read_now=arguments.copy_passphrase_stdin),
        )
    except (CopyError, DataFolderInUseError, DataFormatError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0

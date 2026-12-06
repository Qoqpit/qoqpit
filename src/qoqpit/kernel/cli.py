"""The `qoqpit` command."""

import argparse
import asyncio
import json
import os
import re
import sys
import warnings
from collections.abc import Sequence
from getpass import GetPassWarning, getpass
from importlib.metadata import version
from ipaddress import ip_address

from pydantic import AnyHttpUrl

from qoqpit.kernel.api.schema import openrpc
from qoqpit.kernel.copy_destinations import CopyError
from qoqpit.kernel.copy_encryption import CopyPassphrase
from qoqpit.kernel.core import NAME, Kernel
from qoqpit.kernel.data import data_dir
from qoqpit.kernel.data_format import DataFormatError
from qoqpit.kernel.data_lock import DataFolderInUseError
from qoqpit.kernel.server import HOST, ServeAddress, serve

PORT_VARIABLE = "QOQPIT_PORT"
HOST_VARIABLE = "QOQPIT_HOST"
BROWSER_ORIGIN_VARIABLE = "QOQPIT_BROWSER_ORIGIN"
DEFAULT_PORT = 7800
MAX_PORT = 65535
HTTPS_ORIGIN = re.compile(
    r"https://(?:[a-z0-9.-]+|\[[a-f0-9:.]+\])(?::[0-9]{1,5})?/?",
    re.IGNORECASE | re.ASCII,
)


def _port(text: str) -> int:
    try:
        port = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a port number: {text!r}") from None
    if not 1 <= port <= MAX_PORT:
        raise argparse.ArgumentTypeError(f"port out of range: {port}")
    return port


def _host(text: str) -> str:
    try:
        if "%" not in text:
            return str(ip_address(text))
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected an IP address (IPv4 or IPv6)")


def _browser_origin(text: str) -> str:
    try:
        if HTTPS_ORIGIN.fullmatch(text):
            url = AnyHttpUrl(text)
            if url.port:
                return str(url).removesuffix("/")
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected an HTTPS origin (https://host[:port])")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qoqpit", description=__doc__)
    parser.add_argument("--version", action="version", version=version(NAME))
    commands = parser.add_subparsers(dest="command", required=True)
    serve_command = commands.add_parser("serve", help="start the kernel")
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
    serve_command.add_argument(
        "--host",
        type=_host,
        default=os.environ.get(HOST_VARIABLE) or HOST,
        help=f"IP address to listen on (default: ${HOST_VARIABLE}, else {HOST})",
    )
    serve_command.add_argument(
        "--browser-origin",
        type=_browser_origin,
        default=os.environ.get(BROWSER_ORIGIN_VARIABLE) or None,
        help=f"external HTTPS origin (default: ${BROWSER_ORIGIN_VARIABLE}, if set)",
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
            ServeAddress(port, host=arguments.host, browser_origin=arguments.browser_origin),
            data_dir(),
            restore_from=arguments.restore_from,
            passphrase=_passphrase(read_now=arguments.copy_passphrase_stdin),
        )
    except (CopyError, DataFolderInUseError, DataFormatError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0

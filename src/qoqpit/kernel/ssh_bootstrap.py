"""Start the worker on an authenticated SSH stream and await its ready reply."""

import asyncio
import json
import shlex
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import anyio

from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.kernel.ssh_transport import Transport

CONNECT = 4
BOOT = (
    "import sys\n"
    "if sys.version_info < (3, 11):\n"
    "    sys.exit('Python 3.11 or later is required on the SSH computer')\n"
    "exec(compile(bytes.fromhex(sys.stdin.buffer.readline().decode()), 'ssh_place.py', 'exec'))\n"
)


@dataclass(frozen=True)
class SshEndpoint:
    id: str
    name: str
    key: str
    command: Sequence[str]
    folder: str | None = None
    environment: Mapping[str, str] | None = None
    private_errors: bool = False
    connect_timeout: float = CONNECT


@dataclass(frozen=True)
class SshPreparation:
    command: str
    progress: str
    timeout: float
    timeout_reason: str
    refused: Callable[[str], None]


def worker_command(root: str, folder: str | None, *, private_errors: bool) -> str:
    python = shlex.join(["python3", "-I", "-u", "-X", "utf8", "-c", BOOT, root, folder or ""])
    missing = "python3 is not installed on the SSH computer"
    refusal = (
        shlex.join(["printf", "%s\\n", json.dumps([0, "unreachable", missing])])
        if private_errors
        else f"echo {shlex.quote(missing)} >&2"
    )
    return f"command -v python3 >/dev/null || {{ {refusal}; exit 127; }}; exec {python}"


async def start_worker(
    endpoint: SshEndpoint,
    root: str,
    worker: bytes,
    preparation: SshPreparation | None,
    progress: Callable[[str], None],
) -> Transport:
    command = worker_command(root, endpoint.folder, private_errors=endpoint.private_errors)
    if preparation is not None:
        command = f"{preparation.command}\n{command}"
    try:
        transport = await Transport.open(
            (*endpoint.command, "sh", "-c", shlex.quote(command)),
            endpoint.environment,
            private_errors=endpoint.private_errors,
        )
    except FileNotFoundError as error:
        raise PlaceUnreachableError(
            "the SSH client is not available on the kernel computer"
        ) from error
    try:
        await await_ready(transport, worker, endpoint.connect_timeout, preparation, progress)
    except BaseException:
        with anyio.CancelScope(shield=True):
            await transport.close()
        raise
    return transport


async def await_ready(
    transport: Transport,
    worker: bytes,
    connect_timeout: float,
    preparation: SshPreparation | None,
    progress: Callable[[str], None],
) -> None:
    installing = False

    def begin() -> None:
        nonlocal installing
        if preparation is not None and not installing:
            installing = True
            deadline.reschedule(asyncio.get_running_loop().time() + preparation.timeout)
            progress(preparation.progress)

    try:
        async with asyncio.timeout(connect_timeout) as deadline:
            if preparation is not None:
                transport.on_preparing = begin
            transport.stdin.write(worker)
            await transport.ready
    except TimeoutError as error:
        reason = (
            preparation.timeout_reason
            if preparation is not None and installing
            else f"{transport.computer} timed out during connection"
        )
        raise PlaceUnreachableError(reason) from error
    finally:
        transport.on_preparing = None
        if not transport.ready.done():
            transport.ready.cancel()
        elif not transport.ready.cancelled():
            transport.ready.exception()

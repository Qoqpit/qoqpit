"""Whether the code on disk is newer than the code this kernel runs
(`kernel.restart.status`), and starting the kernel again with it (`kernel.restart.run`)."""

import asyncio
import hashlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import anyio.to_thread

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams, RpcError

CODE = Path(__file__).parents[1]
ANSWER_WAIT = 0.5
"""Seconds between the answer to `restart.run` and the shutdown, so that the answer is sent."""
CHECK_WAIT = 60
UNAVAILABLE = -32000


class RestartStatus(ApiModel):
    needed: bool
    """The kernel's code changed since it started."""
    possible: bool
    """The kernel can start itself again; one not started by `qoqpit serve` cannot."""


class Restart:
    """Set by whatever serves the kernel; None where it cannot be started again."""

    stop: Callable[[], None] | None = None


def code_version(folder: Path) -> str:
    """A digest of what a restart loads: the Python files and the plugins' manifests."""
    digest = hashlib.sha256()
    for path in sorted([*folder.rglob("*.py"), *folder.rglob("plugin.toml")]):
        if "page" in path.relative_to(folder).parts or not path.is_file():
            continue
        stat = path.stat()
        digest.update(f"{path.relative_to(folder)}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode())
    return digest.hexdigest()


def load_failure() -> str | None:
    """Why the code on disk cannot be started, or None when it loads."""
    checked = subprocess.run(  # Why: this Python and a fixed statement.
        [sys.executable, "-c", "import qoqpit.kernel.cli"],
        capture_output=True,
        text=True,
        timeout=CHECK_WAIT,
        check=False,
    )
    if checked.returncode == 0:
        return None
    lines = checked.stderr.strip().splitlines()
    return lines[-1] if lines else "it does not load"


def declare(namespace: Namespace, restart: Restart) -> None:
    started = code_version(CODE)

    @namespace.method("restart.status")
    async def status(_params: NoParams) -> RestartStatus:
        """Whether the kernel's code changed since it started, so a restart would load it."""
        now = await anyio.to_thread.run_sync(code_version, CODE)
        return RestartStatus(needed=now != started, possible=restart.stop is not None)

    @namespace.method("restart.run")
    async def run(_params: NoParams) -> NoParams:
        """Start the kernel again with the code on disk, keeping its address, data and
        sessions; refused when that code does not load."""
        if restart.stop is None:
            raise RpcError(UNAVAILABLE, "This kernel cannot start itself again")
        failure = await anyio.to_thread.run_sync(load_failure)
        if failure is not None:
            raise RpcError(UNAVAILABLE, f"The new code does not load: {failure}")
        asyncio.get_running_loop().call_later(ANSWER_WAIT, restart.stop)
        return NoParams()

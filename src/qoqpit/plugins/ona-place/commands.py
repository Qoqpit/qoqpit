"""Run Ona commands and build the worker's SSH and keep-alive invocations."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import anyio

from qoqpit.plugin_api import LifecycleError, run_process

CLI_TIMEOUT = 30


async def run(
    base: tuple[str, ...], args: Sequence[str], environment: Mapping[str, str], action: str
) -> tuple[str, str, int]:
    try:
        with anyio.fail_after(CLI_TIMEOUT + 5):
            result = await run_process(
                [*base, "--timeout", f"{CLI_TIMEOUT}s", *args], env=environment
            )
    except TimeoutError:
        raise LifecycleError(
            f"Ona timed out trying to {action}. Check the inventory before retrying."
        ) from None
    except OSError:
        raise LifecycleError("the Ona CLI could not be opened") from None
    return (
        result.stdout.decode(errors="replace"),
        result.stderr.decode(errors="replace"),
        result.returncode,
    )


def ssh(base: tuple[str, ...], data: Path, id: str) -> tuple[str, ...]:
    return (
        *base,
        "environment",
        "ssh",
        id,
        "--start=false",
        "--ona-config-dir",
        str(data / "ssh"),
        "--global-config-path",
        str(data / "ssh-config"),
        "--",
        "-T",
        "-oBatchMode=yes",
        "-oForwardAgent=no",
        "-oForwardX11=no",
        "-oEscapeChar=none",
        "-oControlMaster=no",
        "-oControlPath=none",
        "-oConnectTimeout=15",
        "-oServerAliveInterval=5",
        "-oServerAliveCountMax=3",
    )


def keep_alive(base: tuple[str, ...], id: str, seconds: int) -> tuple[str, ...]:
    """Ona's own keep-alive for the environment `id`, held while a sleep of `seconds` runs, so
    a keep-alive that Qoqpit leaves behind ends by itself."""
    keep = ("environment", "keep-alive", "--environment-id", id, "-q")
    return (*base, *keep, "--", "sleep", str(seconds))

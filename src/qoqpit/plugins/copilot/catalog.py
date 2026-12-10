"""Use the CLI's sessionless SDK requests for models and authentication status."""

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

MAX_FRAME = 4 * 1024 * 1024
EXIT_GRACE_SECONDS = 0.5


Listed = tuple[tuple[str, str, tuple[str, ...]], ...]


def usable(result: dict[str, Any]) -> list[dict[str, Any]]:
    """The entries of the models the account may use, each with its id."""
    items = result.get("models")
    found: list[dict[str, Any]] = []
    for entry in items if isinstance(items, list) else ():
        if not isinstance(entry, dict):
            continue
        id, policy = entry.get("id"), entry.get("policy")
        if not isinstance(id, str) or not id.strip():
            continue
        if isinstance(policy, dict) and policy.get("state") == "disabled":
            continue
        found.append(entry)
    return found


def listed(result: dict[str, Any]) -> Listed:
    """Each model's id, name and the reasoning efforts its picker offers, lowest first."""
    models: dict[str, tuple[str, str, tuple[str, ...]]] = {}
    for entry in usable(result):
        id, name = entry["id"], entry.get("name")
        label = " ".join(name.split()) if isinstance(name, str) else ""
        offered = entry.get("supportedReasoningEfforts")
        efforts = [e for e in offered if isinstance(e, str)] if isinstance(offered, list) else []
        models.setdefault(id, (id, label or id, tuple(efforts)))
    return tuple(models.values())


def cheapest(result: dict[str, Any]) -> str | None:
    """The id of the model whose output tokens, then input tokens, cost least by Copilot's own
    prices, the first of equals; None where no model has a price."""
    priced: list[tuple[float, float, str]] = []
    for entry in usable(result):
        billing = entry.get("billing")
        prices = billing.get("tokenPrices") if isinstance(billing, dict) else None
        if isinstance(prices, dict):
            output, given = prices.get("outputPrice"), prices.get("inputPrice")
            if isinstance(output, int | float) and isinstance(given, int | float):
                priced.append((output, given, entry["id"]))
    return min(priced, key=lambda price: price[:2])[2] if priced else None


async def stopped(starting: Awaitable[asyncio.subprocess.Process]) -> None:
    with suppress(OSError):
        process = await starting
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


async def finished(work: Awaitable[None]) -> None:
    """Run `work` to its end even if the caller is cancelled meanwhile, once or again; the
    cancellation is raised after it."""
    running = asyncio.ensure_future(work)
    cancellation: asyncio.CancelledError | None = None
    while not running.done():
        try:
            await asyncio.shield(running)
        except asyncio.CancelledError as error:
            cancellation = cancellation or error
    running.result()
    if cancellation is not None:
        raise cancellation


async def started(start: Awaitable[asyncio.subprocess.Process]) -> asyncio.subprocess.Process:
    """The process `start` starts. Asyncio leaves a process running when its start is
    cancelled, so a cancelled caller lets the start finish and ends the process, even if it is
    cancelled again meanwhile."""
    starting = asyncio.ensure_future(start)
    try:
        return await asyncio.shield(starting)
    except asyncio.CancelledError:
        await finished(stopped(starting))
        raise


async def ended(process: asyncio.subprocess.Process) -> None:
    """`process` given its end of input and a short grace to exit, then killed and collected."""
    if process.stdin is not None:
        process.stdin.close()
    try:
        with suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), EXIT_GRACE_SECONDS)
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


async def request(program: str, environment: Mapping[str, str], method: str) -> dict[str, Any]:
    process = await started(
        asyncio.create_subprocess_exec(
            program,
            "--server",
            "--stdio",
            "--no-auto-update",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=environment,
        )
    )
    try:
        if process.stdin is None or process.stdout is None:
            return {}
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}).encode()
        process.stdin.write(f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        await process.stdin.drain()
        header = await process.stdout.readuntil(b"\r\n\r\n")
        length = int(header.split(b"\r\n", 1)[0].removeprefix(b"Content-Length: "))
        if not 0 < length <= MAX_FRAME:
            return {}
        reply = json.loads(await process.stdout.readexactly(length))
        result = reply.get("result") if isinstance(reply, dict) and reply.get("id") == 1 else None
        return result if isinstance(result, dict) else {}
    finally:
        # A cancelled caller, such as a plugin job whose kernel stops, is cancelled again at
        # each await, so the process is ended and collected out of its reach.
        await finished(ended(process))


async def read_models(program: str, environment: Mapping[str, str]) -> tuple[Listed, str | None]:
    """The listed models and the id of the cheapest, or none."""
    with suppress(OSError, TimeoutError, ValueError, EOFError, asyncio.LimitOverrunError):
        async with asyncio.timeout(15):
            result = await request(program, environment, "models.list")
            return listed(result), cheapest(result)
    return (), None


async def login_status() -> int:
    environment = dict(os.environ)
    environment.pop("GH_TOKEN", None)
    try:
        async with asyncio.timeout(5):
            status = await request("copilot", environment, "auth.getStatus")
        if status.get("isAuthenticated") is True:
            return 0
        if (
            status.get("isAuthenticated") is False
            and not environment.get("COPILOT_GITHUB_TOKEN")
            and not environment.get("GITHUB_TOKEN")
            and await asyncio.to_thread(no_saved_login, environment)
        ):
            return 1
    except (OSError, TimeoutError, ValueError, EOFError, asyncio.LimitOverrunError):
        pass
    return 2


def no_saved_login(environment: Mapping[str, str]) -> bool:
    home = Path(environment.get("COPILOT_HOME") or Path.home() / ".copilot").expanduser()
    try:
        (home / "config.json").lstat()
    except FileNotFoundError:
        return True
    return False


if __name__ == "__main__":
    sys.exit(asyncio.run(login_status()))

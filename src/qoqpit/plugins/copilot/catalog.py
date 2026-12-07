"""Use the CLI's sessionless SDK requests for models and authentication status."""

import asyncio
import json
import os
import sys
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

MAX_FRAME = 4 * 1024 * 1024
EXIT_GRACE_SECONDS = 0.5


def listed(result: dict[str, Any]) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Each model's id, name and the reasoning efforts its picker offers, lowest first."""
    items = result.get("models")
    models: dict[str, tuple[str, str, tuple[str, ...]]] = {}
    for entry in items if isinstance(items, list) else ():
        if not isinstance(entry, dict):
            continue
        id, name, policy = (entry.get(field) for field in ("id", "name", "policy"))
        if not isinstance(id, str) or not id.strip():
            continue
        if isinstance(policy, dict) and policy.get("state") == "disabled":
            continue
        label = " ".join(name.split()) if isinstance(name, str) else ""
        offered = entry.get("supportedReasoningEfforts")
        efforts = [e for e in offered if isinstance(e, str)] if isinstance(offered, list) else []
        models.setdefault(id, (id, label or id, tuple(efforts)))
    return tuple(models.values())


async def request(program: str, environment: Mapping[str, str], method: str) -> dict[str, Any]:
    process = await asyncio.create_subprocess_exec(
        program,
        "--server",
        "--stdio",
        "--no-auto-update",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=environment,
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


async def read_models(
    program: str, environment: Mapping[str, str]
) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    with suppress(OSError, TimeoutError, ValueError, EOFError, asyncio.LimitOverrunError):
        async with asyncio.timeout(15):
            return listed(await request(program, environment, "models.list"))
    return ()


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

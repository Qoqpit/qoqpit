"""Use the CLI's read-only, sessionless SDK models request."""

import asyncio
import json
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from qoqpit.plugin_api import Model

MAX_FRAME = 4 * 1024 * 1024


def listed(frame: dict[str, Any]) -> tuple[Model, ...]:
    result = frame.get("result")
    items = result.get("models") if isinstance(result, dict) else None
    models: dict[str, Model] = {}
    for entry in items if isinstance(items, list) else ():
        if not isinstance(entry, dict):
            continue
        id, name, policy = (entry.get(field) for field in ("id", "name", "policy"))
        if not isinstance(id, str) or not id.strip():
            continue
        if isinstance(policy, dict) and policy.get("state") == "disabled":
            continue
        label = " ".join(name.split()) if isinstance(name, str) else ""
        models.setdefault(id, Model(id, label or id))
    return tuple(models.values())


async def catalog(program: str, environment: Mapping[str, str]) -> tuple[Model, ...]:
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
            return ()
        payload = b'{"jsonrpc":"2.0","id":1,"method":"models.list","params":{}}'
        process.stdin.write(f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        await process.stdin.drain()
        header = await process.stdout.readuntil(b"\r\n\r\n")
        length = int(header.split(b"\r\n", 1)[0].removeprefix(b"Content-Length: "))
        if not 0 < length <= MAX_FRAME:
            return ()
        reply = json.loads(await process.stdout.readexactly(length))
        return listed(reply) if isinstance(reply, dict) and reply.get("id") == 1 else ()
    finally:
        if process.stdin is not None:
            process.stdin.close()
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


async def read_models(program: str, environment: Mapping[str, str]) -> tuple[Model, ...]:
    with suppress(OSError, TimeoutError, ValueError, EOFError, asyncio.LimitOverrunError):
        async with asyncio.timeout(15):
            return await catalog(program, environment)
    return ()

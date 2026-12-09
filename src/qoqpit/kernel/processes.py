"""Start processes so that a cancelled caller leaves nothing of them behind."""

import asyncio
import subprocess
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path

import anyio
from anyio.abc import ByteReceiveStream, Process


async def finished(work: Awaitable[object]) -> None:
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


async def stopped[T](starting: Awaitable[T], stop: Callable[[T], Awaitable[object]]) -> None:
    with suppress(OSError):
        await stop(await starting)


async def started[T](start: Awaitable[T], stop: Callable[[T], Awaitable[object]]) -> T:
    """What `start` gives. Asyncio leaves a process running when its start is cancelled, so a
    cancelled caller lets the start finish and ends what it gave with `stop`."""
    starting = asyncio.ensure_future(start)
    try:
        return await asyncio.shield(starting)
    except asyncio.CancelledError:
        await finished(stopped(starting, stop))
        raise


async def ended(process: Process) -> None:
    with suppress(ProcessLookupError):
        process.kill()
    await process.aclose()


async def drain(stream: ByteReceiveStream | None, into: list[bytes]) -> None:
    if stream is not None:
        into.extend([chunk async for chunk in stream])


async def run_process(  # noqa: PLR0913 - the options of anyio.run_process that Qoqpit uses
    command: Sequence[str],
    *,
    data: bytes | None = None,
    stdin: int | None = None,
    stderr: int = subprocess.PIPE,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """`command` run as `anyio.run_process` runs it, with `data` on its standard input; a
    cancellation kills the process and collects it, also while it is starting."""
    process = await started(
        anyio.open_process(
            command, stdin=subprocess.PIPE if data else stdin, stderr=stderr, cwd=cwd, env=env
        ),
        ended,
    )
    output: list[bytes] = []
    errors: list[bytes] = []
    async with process:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(drain, process.stdout, output)
            tasks.start_soon(drain, process.stderr, errors)
            if process.stdin is not None and data:
                await process.stdin.send(data)
                await process.stdin.aclose()
        status = await process.wait()
    return subprocess.CompletedProcess(
        command, status, b"".join(output), b"".join(errors) if process.stderr is not None else None
    )

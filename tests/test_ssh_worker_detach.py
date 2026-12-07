"""Reap a control client that cannot leave when its stdin closes."""

import asyncio
import signal
import sys
from contextlib import suppress
from pathlib import Path

import pytest

from qoqpit.remote.ssh_place import Worker, spawn_command

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("cancel", [False, True], ids=["timeout", "cancelled"])
async def test_detach_reaps_a_client_that_does_not_read_stdin(
    tmp_path: Path, *, cancel: bool
) -> None:
    worker = Worker(tmp_path, None)
    client = await spawn_command(
        [sys.executable, "-I", "-c", "import time; time.sleep(20)"],
        tmp_path,
        attach=True,
    )
    worker.clients["held"] = client
    detach = asyncio.create_task(worker.detach("held"))
    try:
        async with asyncio.timeout(5):
            if cancel:
                await asyncio.sleep(0)
                assert client.stdin is not None
                assert client.stdin.is_closing()
                detach.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await detach
            else:
                await detach
        assert client.returncode == -signal.SIGKILL
        assert client.stdin is not None
        assert client.stdin.is_closing()
        assert client.stdout is not None
        assert client.stdout.at_eof()
        assert client.streams.reaped.is_set()
        assert client.streams.closed.is_set()
        assert worker.clients == {}
    finally:
        if not detach.done():
            detach.cancel()
            await asyncio.gather(detach, return_exceptions=True)
        if client.returncode is None:
            with suppress(ProcessLookupError):
                client.kill()
            await client.communicate()

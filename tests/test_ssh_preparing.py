"""Package preparation shares a connection with the worker's later ready reply."""

import asyncio
import sys
from pathlib import Path

import pytest

from qoqpit.kernel.places import PlaceState, PlaceUnreachableError
from qoqpit.kernel.ssh_bootstrap import SshPreparation
from qoqpit.kernel.ssh_place import SshEndpoint, SshPlace

pytestmark = pytest.mark.anyio
CONNECT = 1.0
PREPARE = 4.0
PREPARING = "Installing Python and tmux on the Ona machine"
STDIO = r"""
import sys
import time
from pathlib import Path

gate = Path(sys.argv[1])
assert sys.stdin.readline() == 'worker payload\n'
print('[0,"preparing",null]', flush=True)
until = time.monotonic() + 6
while not gate.exists():
    if time.monotonic() >= until:
        sys.exit('fixture was not released')
    time.sleep(0.01)
print('[0,"ok",true]', flush=True)
sys.stdin.read()
"""
REPEATING = r"""
import select
import sys

sys.stdin.readline()
while True:
    print('[0,"preparing",null]', flush=True)
    readable, _, _ = select.select([sys.stdin], [], [], 0.02)
    if readable and not sys.stdin.readline():
        break
"""


class PreparingPlace(SshPlace):
    preparation_timeout = PREPARE

    async def prepare_connection(self) -> SshPreparation:
        return SshPreparation(
            "true", PREPARING, self.preparation_timeout, "preparation timed out", lambda _: None
        )


async def test_preparing_keeps_the_first_connection_waiting_for_the_worker(tmp_path: Path) -> None:
    path = tmp_path / "release-worker"
    reported: asyncio.Queue[PlaceState] = asyncio.Queue()
    endpoint = SshEndpoint(
        "ona-fixture",
        "Ona fixture",
        "fixture",
        (sys.executable, "-c", STDIO, str(path)),
        private_errors=True,
        connect_timeout=CONNECT,
    )
    place = PreparingPlace(
        endpoint, b"worker payload\n", lambda _, state: reported.put_nowait(state)
    )
    opening = asyncio.create_task(place.connect())
    progress = asyncio.create_task(reported.get())
    try:
        async with asyncio.timeout(PREPARE):
            await asyncio.wait((opening, progress), return_when=asyncio.FIRST_COMPLETED)
            if opening.done():
                opening.result()
                pytest.fail("the connection returned before the worker was released")
            assert progress.result() == PlaceState(reachable=False, reason=PREPARING)
            assert await place.list_known() == (progress.result(), [])
            await asyncio.sleep(CONNECT + 0.05)
            assert not opening.done()
            path.touch()
            transport = await opening
            assert transport.ready.result() is True
            assert (await reported.get()).reachable
    finally:
        path.touch()
        opening.cancel()
        progress.cancel()
        await asyncio.gather(opening, progress, return_exceptions=True)
        await place.close()


@pytest.mark.parametrize("cancel", [False, True])
async def test_repeated_progress_keeps_the_first_deadline_and_can_be_cancelled(
    *, cancel: bool
) -> None:
    started = asyncio.Event()

    def report(_id: str, state: PlaceState) -> None:
        if state.reason == PREPARING:
            started.set()

    endpoint = SshEndpoint(
        "ona-fixture",
        "Ona fixture",
        "fixture",
        (sys.executable, "-c", REPEATING),
        private_errors=True,
        connect_timeout=CONNECT,
    )
    place = PreparingPlace(endpoint, b"worker payload\n", report)
    place.preparation_timeout = 0.5
    opening = asyncio.create_task(place.connect())
    try:
        async with asyncio.timeout(3):
            await started.wait()
            if cancel:
                opening.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await opening
                assert (await place.list_known())[0].reason != PREPARING
            else:
                with pytest.raises(PlaceUnreachableError, match="preparation timed out"):
                    await opening
                assert (await place.list_known())[0].reason == "preparation timed out"
    finally:
        opening.cancel()
        await asyncio.gather(opening, return_exceptions=True)
        await place.close()

"""A command's output descriptors can outlive it on the far computer."""

import asyncio
import os
import signal
import socket
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest

from qoqpit.kernel.places import CommandResult
from qoqpit.remote.ssh_place import Worker
from tests.ssh_place import computer, connected

pytestmark = pytest.mark.anyio
HAND_OFF = (
    "import os, socket, sys, time\n"
    "with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:\n"
    "    sender.connect(sys.argv[1])\n"
    "    pids = f'{os.getpid()} {os.getppid()}'.encode()\n"
    "    socket.send_fds(sender, [pids], [1, 2])\n"
    "time.sleep(30)\n"
)
LARGE_OUTPUT = (
    "import os, sys\n"
    "sys.stdout.buffer.write(f'{os.getppid()}\\n'.encode() + b'x' * 262145)\n"
    "sys.stderr.buffer.write(b'y' * 262147)\n"
    "sys.exit(7)\n"
)


@contextmanager
def output_receiver() -> Iterator[tuple[socket.socket, str]]:
    with (
        TemporaryDirectory(dir="/tmp", prefix="qoqpit-ssh-output-") as folder,
        socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver,
    ):
        address = str(Path(folder) / "output.sock")
        receiver.bind(address)
        receiver.settimeout(5)
        yield receiver, address


def closed_pipes(writers: list[int]) -> None:
    for writer in writers:
        with pytest.raises(BrokenPipeError):
            os.write(writer, b"output from the independent holder")


async def test_a_remote_timeout_closes_its_pipes_while_another_process_holds_the_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (
        computer(tmp_path, monkeypatch) as remote,
        output_receiver() as (receiver, address),
    ):
        async with connected(tmp_path / "kernel", remote) as (_, place):
            assert (await place.run(["true"], 2)).exit_code == 0
            command = [sys.executable, "-I", "-c", HAND_OFF, address]
            received: list[int] = []
            began = time.monotonic()
            calling = asyncio.create_task(place.run(command, 1))
            try:
                data, received, _, _ = await asyncio.to_thread(socket.recv_fds, receiver, 64, 2)
                pid, worker = map(int, data.split())
                assert len(received) == 2
                done, _ = await asyncio.wait((calling,), timeout=2)
                elapsed = time.monotonic() - began
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
                for writer in received:
                    os.fstat(writer)
                assert done == {calling}, (
                    f"SSH worker {worker} was still waiting at {elapsed:.3f}s "
                    f"after command {pid} was reaped with both output descriptors retained"
                )
                assert 0.9 <= elapsed < 2
                assert (await calling) == CommandResult(None, b"", b"", timed_out=True)
                closed_pipes(received)
                sys.stdout.write(f"SSH timeout replied at {elapsed:.3f}s with both pipes closed\n")
                follow_up = await place.run([sys.executable, "-I", "-c", LARGE_OUTPUT], 2)
                expected = str(worker).encode() + b"\n" + b"x" * 262_145
                assert follow_up == CommandResult(7, expected, b"y" * 262_147, timed_out=False)
                assert remote.connections() == 1
            finally:
                for descriptor in received:
                    os.close(descriptor)
                async with asyncio.timeout(5):
                    await calling


def observe_command(
    stage: str, monkeypatch: pytest.MonkeyPatch, reached: asyncio.Event, release: asyncio.Event
) -> list[asyncio.SubprocessTransport]:
    loop = asyncio.get_running_loop()
    spawn, communicate = loop.subprocess_exec, asyncio.subprocess.Process.communicate
    children: list[asyncio.SubprocessTransport] = []

    async def hold_spawn(*args: Any, **kwargs: Any) -> Any:
        transport, protocol = await spawn(*args, **kwargs)
        children.append(transport)
        reached.set()
        await release.wait()
        return transport, protocol

    async def watch_communicate(
        process: asyncio.subprocess.Process, data: bytes | None = None
    ) -> tuple[bytes, bytes]:
        reached.set()
        return await communicate(process, data)

    if stage == "starting":
        monkeypatch.setattr(loop, "subprocess_exec", hold_spawn)
    else:
        monkeypatch.setattr(asyncio.subprocess.Process, "communicate", watch_communicate)
    return children


@pytest.mark.parametrize("stage", ["starting", "running"])
async def test_a_cancelled_worker_command_reaps_the_process_and_closes_retained_pipes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    worker = Worker(tmp_path, str(tmp_path))
    reached, release = asyncio.Event(), asyncio.Event()
    children = observe_command(stage, monkeypatch, reached, release)
    with output_receiver() as (receiver, address):
        command = [sys.executable, "-I", "-c", HAND_OFF, address]
        calling = asyncio.create_task(worker.action("run", [command, None, 30]))
        received: list[int] = []
        try:
            async with asyncio.timeout(5):
                await reached.wait()
                data, received, _, _ = await asyncio.to_thread(socket.recv_fds, receiver, 64, 2)
            pid = int(data.split()[0])
            assert len(received) == 2
            assert calling.cancel("cancel remote command")
            await asyncio.sleep(0)
            assert calling.cancel("a later cancellation")
            release.set()
            done, _ = await asyncio.wait((calling,), timeout=2)
            assert done == {calling}
            with pytest.raises(asyncio.CancelledError, match="cancel remote command"):
                await calling
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            closed_pipes(received)
        finally:
            release.set()
            for descriptor in received:
                os.close(descriptor)
            if not calling.done() and not calling.cancelling():
                calling.cancel()
            for child in children:
                if child.get_returncode() is None:
                    with suppress(ProcessLookupError):
                        os.killpg(child.get_pid(), signal.SIGKILL)
                child.close()
            with suppress(asyncio.CancelledError):
                await calling

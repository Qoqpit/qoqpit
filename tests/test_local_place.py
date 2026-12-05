"""What the local place does beyond the contract: tmux on its own socket only."""

import asyncio
import gc
import os
import signal
import stat
from contextlib import suppress
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.places import Place, PlaceUnreachableError, TerminalSpec
from qoqpit.testing.places import POLISH, WAIT, read_until
from tests.places import kernel_place, own_tmux, socket_of

pytestmark = pytest.mark.anyio


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def is_socket(path: Path) -> bool:
    return path.is_socket()


def any_tmux_folder(folder: Path) -> bool:
    return any(folder.glob("tmux-*"))


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A folder for a terminal, by its real path, as `pwd` shows it."""
    (tmp_path / "work").mkdir()
    return (tmp_path / "work").resolve()


async def test_a_terminal_outlives_the_kernel(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        first = await kernel_place(data)
        started = await first.start(TerminalSpec("kept", ["sh", "-c", "echo before; exec cat"]))
        async with first.attach("kept") as attachment:
            await read_until(attachment, "before")

        second = await kernel_place(data)

        assert await second.terminals() == [started]
        async with second.attach("kept") as attachment:
            await read_until(attachment, "before")


async def test_a_terminal_starts_in_its_folder_with_its_environment(
    tmp_path: Path, work: Path
) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        place = await kernel_place(data)
        command = ["sh", "-c", 'echo "x=$X"; pwd; exec cat']
        spec = TerminalSpec("env", command, folder=str(work), environment={"X": POLISH})
        await place.start(spec)

        async with place.attach("env") as attachment:
            seen = await read_until(attachment, f"x={POLISH}")
            await read_until(attachment, str(work), seen)


async def ended(place: Place, name: str) -> None:
    async with asyncio.timeout(WAIT):
        while {t.name: t for t in await place.terminals()}[name].alive:  # noqa: ASYNC110 - tmux tells no one
            await asyncio.sleep(0.05)


async def test_a_command_that_ends_at_once_leaves_its_screen_until_the_terminal_ends(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        place = await kernel_place(data)
        await place.start(TerminalSpec("ended", ["echo", POLISH]))
        await ended(place, "ended")

        async with place.attach("ended") as attachment:
            screen = await attachment.read()
        await place.end("ended")

        assert POLISH in screen.decode()
        assert await place.terminals() == []


async def test_an_ended_command_leaves_its_whole_screen(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        place = await kernel_place(data)
        await place.start(TerminalSpec("full", ["seq", "-f", "line %g", "30"]))
        await ended(place, "full")

        async with place.attach("full") as attachment:
            screen = (await attachment.read()).decode()

        assert "line 7\r\n" not in screen
        assert "line 8\r\n" in screen
        assert "line 30\r\n" in screen
        assert "Pane is dead" not in screen


async def test_launch_files_are_the_owners_alone(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        place = await kernel_place(data)
        files = {"run.sh": b"#!/bin/sh\necho ran\n", "secret/token": b"t"}
        folder = Path(await place.prepare("modes", files, executable=["run.sh"]))

        assert folder.is_relative_to(data)
        assert mode_of(folder) == 0o700
        assert mode_of(folder / "secret") == 0o700
        assert mode_of(folder / "run.sh") == 0o700
        assert mode_of(folder / "secret" / "token") == 0o600
        result = await place.run([str(folder / "run.sh")], time_limit=WAIT)
        assert result.stdout == b"ran\n"


async def test_tmux_runs_only_on_the_plugins_own_socket(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        place = await kernel_place(data)
        await place.start(TerminalSpec("own", ["cat"]))

        assert is_socket(socket_of(data))
        assert not any_tmux_folder(tmp_path)


async def test_without_a_data_directory_the_place_is_unreachable() -> None:
    place = await kernel_place(None)

    state = await place.state()
    assert not state.reachable
    assert state.reason
    with pytest.raises(PlaceUnreachableError):
        await place.start(TerminalSpec("none", ["cat"]))
    with pytest.raises(PlaceUnreachableError):
        await place.terminals()


def observe_command(
    monkeypatch: pytest.MonkeyPatch, stage: str, started: asyncio.Event, release: asyncio.Event
) -> list[asyncio.subprocess.Process]:
    captured: list[asyncio.subprocess.Process] = []
    spawn = asyncio.create_subprocess_exec

    async def capture(*args: str, **options: Any) -> asyncio.subprocess.Process:
        process = await spawn(*args, **options)
        captured.append(process)
        if stage == "starting":
            started.set()
            await release.wait()
        else:
            communicate = process.communicate

            async def seen(data: bytes | None = None) -> tuple[bytes, bytes]:
                started.set()
                return await communicate(data)

            monkeypatch.setattr(process, "communicate", seen)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)
    return captured


@pytest.mark.parametrize("stage", ["starting", "running"])
async def test_a_cancelled_command_reaps_the_process_and_closes_its_pipes(
    monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    place = await kernel_place(None)
    started, release = asyncio.Event(), asyncio.Event()
    captured = observe_command(monkeypatch, stage, started, release)
    async with asyncio.timeout(WAIT):
        calling = asyncio.create_task(place.run(["sleep", "30"], time_limit=WAIT))
        try:
            await started.wait()
            calling.cancel()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await calling
            (process,) = captured
            assert process.returncode == -signal.SIGKILL
            assert process.stdout is not None
            assert process.stderr is not None
            assert process.stdout.at_eof()
            assert process.stderr.at_eof()
        finally:
            for process in captured:
                if process.returncode is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    await process.communicate()


async def tmux_server_pid(socket: Path) -> int:
    command = await asyncio.create_subprocess_exec(
        "tmux",
        "-S",
        str(socket),
        "display-message",
        "-p",
        "#{pid}",
        stdout=asyncio.subprocess.PIPE,
    )
    stdout, _ = await command.communicate()
    assert command.returncode == 0
    return int(stdout)


@pytest.mark.parametrize("stage", ["starting", "running"])
async def test_a_cancelled_terminal_listing_reaps_its_tmux_client_and_closes_its_pipes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    data = tmp_path / "data"
    with own_tmux(data) as socket:
        place: Place = await kernel_place(data)
        terminal = await place.start(TerminalSpec("kept", ["cat"]))
        server = await tmux_server_pid(socket)
        started, release = asyncio.Event(), asyncio.Event()
        with monkeypatch.context() as patch:
            captured = observe_command(patch, stage, started, release)
            os.kill(server, signal.SIGSTOP)
            try:
                await cancel_listing(place, started, release, captured)
            finally:
                os.kill(server, signal.SIGCONT)
        captured.clear()
        assert await place.terminals() == [terminal]
    gc.collect()


async def cancel_listing(
    place: Place,
    started: asyncio.Event,
    release: asyncio.Event,
    captured: list[asyncio.subprocess.Process],
) -> None:
    async with asyncio.timeout(WAIT):
        listing = asyncio.create_task(place.terminals())
        try:
            await started.wait()
            (client,) = captured
            before = client.returncode
            assert before is None
            assert client.stdout is not None
            assert client.stderr is not None
            listing.cancel("cancel terminal listing")
            release.set()
            with pytest.raises(asyncio.CancelledError, match="cancel terminal listing"):
                await listing
            assert (client.returncode, client.stdout.at_eof(), client.stderr.at_eof()) == (
                -signal.SIGKILL,
                True,
                True,
            )
        finally:
            if not listing.done():
                listing.cancel()
                release.set()
                with suppress(asyncio.CancelledError):
                    await listing
            for client in captured:
                if client.returncode is None:
                    client.kill()
                    await client.communicate()


async def test_a_cancelled_attachment_reaps_its_tmux_client_and_keeps_the_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        place: Place = await kernel_place(data)
        terminal = await place.start(TerminalSpec("kept", ["cat"]))
        spawn = asyncio.create_subprocess_exec
        captured: list[asyncio.subprocess.Process] = []

        async def capture(*args: str, **options: Any) -> asyncio.subprocess.Process:
            process = await spawn(*args, **options)
            if "attach-session" in args:
                captured.append(process)
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)
        attached = anyio.Event()
        with anyio.fail_after(WAIT):
            try:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(hold_attachment, place, attached, captured)
                    await attached.wait()
                    tasks.cancel_scope.cancel()
                (client,) = captured
                assert client.stdin is not None
                assert client.stdin.is_closing()
                assert client.stdout is not None
                assert (client.returncode, client.stdout.at_eof()) == (-signal.SIGKILL, True)
            finally:
                for client in captured:
                    if client.returncode is None:
                        client.kill()
                        await client.communicate()

        assert await place.terminals() == [terminal]


async def hold_attachment(
    place: Place, attached: anyio.Event, captured: list[asyncio.subprocess.Process]
) -> None:
    async with place.attach("kept"):
        (client,) = captured
        client.send_signal(signal.SIGSTOP)
        attached.set()
        await anyio.sleep_forever()

"""What the local place does beyond the contract: tmux on its own socket only."""

import asyncio
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import aclosing, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
import pytest

from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.local_worker import LocalTransport
from qoqpit.kernel.places import (
    PLACES,
    Place,
    PlaceUnreachableError,
    TerminalNotFoundError,
    TerminalSpec,
)
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.place_reading import POLISH, WAIT, read_until
from tests.places import kernel_place, own_tmux, socket_of
from tests.sessions import IN_A_TERMINAL, listed, refusal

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


async def test_two_terminal_lists_wait_for_the_same_local_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opening, ready = anyio.Event(), anyio.Event()
    real_open = LocalTransport.open

    async def open_worker(
        command: Sequence[str], environment: Mapping[str, str] | None, *, private_errors: bool
    ) -> LocalTransport:
        opening.set()
        await ready.wait()
        return await real_open(command, environment, private_errors=private_errors)

    replies: list[tuple[bool, str | None]] = []
    kernel = Kernel(tmp_path / "data")

    async def list_terminals() -> None:
        result = await kernel.call("kernel.terminals.list")
        local = next(place for place in result["places"] if place["id"] == "local")
        replies.append((local["reachable"], local.get("reason")))

    monkeypatch.setattr(LocalTransport, "open", open_worker)
    with own_tmux(tmp_path / "data"):
        async with kernel.running(), anyio.create_task_group() as tasks:
            tasks.start_soon(list_terminals)
            await opening.wait()
            tasks.start_soon(list_terminals)
            await anyio.wait_all_tasks_blocked()
            ready.set()

    assert replies == [(True, None), (True, None)]


@pytest.mark.parametrize("exists", [True, False], ids=["existing-file", "new-file"])
async def test_local_follow_keeps_lines_written_while_the_worker_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, exists: bool
) -> None:
    opening, ready = anyio.Event(), anyio.Event()
    real_open = LocalTransport.open

    async def open_worker(
        command: Sequence[str], environment: Mapping[str, str] | None, *, private_errors: bool
    ) -> LocalTransport:
        opening.set()
        await ready.wait()
        return await real_open(command, environment, private_errors=private_errors)

    log = tmp_path / "log"
    if exists:
        log.write_bytes(b"already there\n")
    monkeypatch.setattr(LocalTransport, "open", open_worker)
    with own_tmux(tmp_path / "data"):
        async with kernel_place(tmp_path / "data") as place, anyio.create_task_group() as tasks:

            async def first_line() -> None:
                stream = place.follow(str(log))
                assert isinstance(stream, AsyncGenerator)
                with anyio.fail_after(5):
                    async with aclosing(stream):
                        assert await anext(stream) == b"first new line\n"

            tasks.start_soon(first_line)
            with anyio.fail_after(5):
                await opening.wait()
            with log.open("ab") as file:
                file.write(b"first new line\n")
            ready.set()


async def test_a_missing_local_program_refuses_the_start_and_allows_retry(tmp_path: Path) -> None:
    data = tmp_path / "data"
    kernel = Kernel(data)
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    program = "qoqpit-test-command-not-installed"
    harness.program = [program]
    kernel.contributions.add(HARNESSES, "test", harness)
    params = {
        "harness": "fake",
        "place": "local",
        "folder": str(tmp_path),
        "operationKey": "start-after-install",
    }

    with own_tmux(data):
        async with kernel.running():
            method = "kernel.sessions.create"
            refused = await refusal(kernel, method, params)
            reason = f"the agent did not start: {program} is not installed on this computer"
            assert refused.code == REFUSED
            assert refused.data == {"reason": reason}
            assert (await refusal(kernel, method, params)).data == refused.data
            assert await listed(kernel) == []
            assert (await kernel.call("kernel.terminals.list"))["terminals"] == []

            harness.program = ["sh", "-c", "exec cat"]
            started = await kernel.call(method, params)
            assert started["state"] == "idle"
            assert (await kernel.call(method, params))["id"] == started["id"]


@pytest.mark.usefixtures("measure_plugin_launchers")
async def test_start_refuses_a_file_as_the_working_folder_without_keeping_the_key(
    tmp_path: Path,
) -> None:
    data, folder = tmp_path / "data", tmp_path / "work"
    folder.write_text("original")
    kernel = Kernel(data)
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec cat"]
    kernel.contributions.add(HARNESSES, "test", harness)
    params = {
        "harness": "fake",
        "place": "local",
        "folder": str(folder),
        "operationKey": "start-after-correcting-folder",
    }

    with own_tmux(data):
        async with kernel.running():
            method = "kernel.sessions.create"
            error = await refusal(kernel, method, params)
            reason = (
                f"the agent did not start: could not prepare the folder on This computer: "
                f"{str(folder)!r} is not a directory"
            )
            terminals = (await kernel.call("kernel.terminals.list"))["terminals"]
            saved = json.loads((data / "sessions.json").read_text())["sessions"]
            assert (error.code, error.data, len(await listed(kernel)), len(saved), terminals) == (
                REFUSED,
                {"reason": reason},
                0,
                0,
                [],
            )

            assert folder.read_text() == "original"
            folder.unlink()
            folder.mkdir()
            kept = folder / "existing.txt"
            kept.write_text("keep this")
            started = await kernel.call(method, params)
            assert kept.read_text() == "keep this"
            assert (await kernel.call(method, params))["id"] == started["id"]
            assert [row["id"] for row in await listed(kernel)] == [started["id"]]
            terminals = (await kernel.call("kernel.terminals.list"))["terminals"]
            assert [row["name"] for row in terminals] == [started["terminal"]]


@pytest.mark.usefixtures("measure_plugin_launchers")
@pytest.mark.skipif(os.geteuid() == 0, reason="root can create folders without write permissions")
async def test_start_refuses_a_folder_that_the_session_account_cannot_create(
    tmp_path: Path,
) -> None:
    data, parent = tmp_path / "data", tmp_path / "restricted"
    parent.mkdir(mode=0o500)
    folder = parent / "missing"
    kernel = Kernel(data)
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    kernel.contributions.add(HARNESSES, "test", harness)
    params = {
        "harness": "fake",
        "place": "local",
        "folder": str(folder),
        "operationKey": "start-without-write-permission",
    }

    try:
        with own_tmux(data):
            async with kernel.running():
                error = await refusal(kernel, "kernel.sessions.create", params)
                assert error.code == REFUSED
                assert "Permission denied" in error.data["reason"]
                assert str(folder) in error.data["reason"]
                assert "operation" not in error.data
                assert await listed(kernel) == []
                assert (await kernel.call("kernel.terminals.list"))["terminals"] == []
                assert not folder.exists()
    finally:
        parent.chmod(0o700)


async def test_a_terminal_outlives_the_kernel(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        async with kernel_place(data) as first:
            started = await first.start(TerminalSpec("kept", ["sh", "-c", "echo before; exec cat"]))
            async with first.attach("kept") as attachment:
                await read_until(attachment, "before")

        kernel = Kernel(data)
        async with kernel.running():
            listing = await kernel.call("kernel.terminals.list")
            assert [entry["name"] for entry in listing["terminals"]] == ["kept"]
            second = kernel.contributions.of(PLACES)["local"].implementation
            assert await second.terminals() == [started]
            async with second.attach("kept") as attachment:
                await read_until(attachment, "before")


async def test_a_terminal_starts_in_its_folder_with_its_environment(
    tmp_path: Path, work: Path
) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        async with kernel_place(data) as place:
            command = ["sh", "-c", 'echo "x=$X"; pwd; exec cat']
            # A slow attachment reads what is already printed as the screen, row by row: the
            # folder's path, which a long temporary folder makes wider than 80 columns, must
            # fit on one row to be read whole.
            wide = max(80, len(str(work)) + 1)
            spec = TerminalSpec(
                "env", command, folder=str(work), environment={"X": POLISH}, width=wide
            )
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
        async with kernel_place(data) as place:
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
        async with kernel_place(data) as place:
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
        async with kernel_place(data) as place:
            files = {"run.sh": b"#!/bin/sh\necho ran\n", "secret/token": b"t"}
            folder = Path(await place.prepare("modes", files, executable=["run.sh"]))

            assert folder.is_relative_to(data)
            assert mode_of(folder) == 0o700
            assert mode_of(folder / "secret") == 0o700
            assert mode_of(folder / "run.sh") == 0o700
            assert mode_of(folder / "secret" / "token") == 0o600
            result = await place.run([str(folder / "run.sh")], time_limit=WAIT)
            assert result.stdout == b"ran\n"


def tmux_on(socket_path: Path, *args: str) -> str:
    tmux = shutil.which("tmux")
    assert tmux is not None
    command = [tmux, "-S", socket_path.name, *args]
    return subprocess.run(
        command, cwd=socket_path.parent, capture_output=True, text=True, check=True
    ).stdout


async def test_a_terminal_ended_twice_is_gone_while_tmux_outlives_its_last_session(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data"
    with own_tmux(data) as socket_path:
        async with kernel_place(data) as place:
            await place.start(TerminalSpec("twice", ["cat"]))
            await asyncio.to_thread(tmux_on, socket_path, "set-option", "-g", "exit-empty", "off")
            await place.end("twice")

            with pytest.raises(TerminalNotFoundError):
                await place.end("twice")
            assert await asyncio.to_thread(tmux_on, socket_path, "list-sessions") == ""


async def test_a_worker_whose_tmux_has_no_socket_or_no_session_lists_no_terminals(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data"
    with own_tmux(data) as socket_path:
        async with kernel_place(data) as place:
            assert not socket_path.exists()
            assert await place.terminals() == []
            await place.start(TerminalSpec("listed", ["cat"]))
            await asyncio.to_thread(tmux_on, socket_path, "set-option", "-g", "exit-empty", "off")
            await place.end("listed")

            assert await place.terminals() == []
            assert await asyncio.to_thread(tmux_on, socket_path, "list-sessions") == ""


async def test_tmux_runs_only_on_the_plugins_own_socket(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        async with kernel_place(data) as place:
            await place.start(TerminalSpec("own", ["cat"]))

            assert is_socket(socket_of(data))
            assert not any_tmux_folder(tmp_path)


async def test_local_terminal_survives_detach_with_destroy_unattached_in_user_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".tmux.conf").write_text("set -g destroy-unattached on\n")
    monkeypatch.setenv("HOME", str(home))
    data = tmp_path / "data"
    with own_tmux(data):
        async with kernel_place(data) as place:
            started = await place.start(TerminalSpec("keep", ["sh", "-c", "echo ready; exec cat"]))
            async with place.attach("keep") as attachment:
                await read_until(attachment, "ready")

            assert await place.terminals() == [started]
            async with place.attach("keep") as attachment:
                await read_until(attachment, "ready")


async def test_without_a_data_directory_the_place_is_unreachable() -> None:
    async with kernel_place(None) as place:
        state = await place.state()
        assert not state.reachable
        assert state.reason
        with pytest.raises(PlaceUnreachableError):
            await place.start(TerminalSpec("none", ["cat"]))
        with pytest.raises(PlaceUnreachableError):
            await place.terminals()


async def test_cancelling_a_local_command_joins_the_worker_cleanup(tmp_path: Path) -> None:
    async with kernel_place(tmp_path / "data") as place:
        await cancel_while_output_is_held(place)


async def cancel_while_output_is_held(place: Place) -> None:
    hand_off = (
        "import os, socket, sys, time\n"
        "with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:\n"
        "    sender.connect(sys.argv[1])\n"
        "    socket.send_fds(sender, [str(os.getpid()).encode()], [1])\n"
        "time.sleep(30)\n"
    )
    with (
        TemporaryDirectory(dir="/tmp", prefix="qoqpit-output-") as folder,
        socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver,
    ):
        address = str(Path(folder) / "output.sock")
        receiver.bind(address)
        receiver.settimeout(WAIT)
        command = [sys.executable, "-c", hand_off, address]
        calling = asyncio.create_task(place.run(command, time_limit=30))
        received: list[int] = []
        try:
            data, received, _, _ = await anyio.to_thread.run_sync(socket.recv_fds, receiver, 32, 1)
            (writer,) = received
            pid = int(data)
            assert calling.cancel("cancel command with shared output")
            await asyncio.sleep(0)
            assert calling.cancel("a later cancellation")
            done, _ = await asyncio.wait((calling,), timeout=2)
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            os.fstat(writer)
            assert done == {calling}, "shutdown waited on stdout after the client was reaped"
            with pytest.raises(BrokenPipeError):
                os.write(writer, b"still open for writing")
            with pytest.raises(asyncio.CancelledError, match="cancel command with shared output"):
                await calling
        finally:
            for descriptor in received:
                os.close(descriptor)
            if not calling.done() and not calling.cancelling():
                calling.cancel()
            with suppress(asyncio.CancelledError):
                await calling

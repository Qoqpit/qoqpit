"""Connections, terminals and an isolated harness on the disposable SSH computer."""

import asyncio
import gc
import json
import os
import shlex
import signal
import sys
import time
from collections.abc import Iterator
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, TextIO

import pytest

from qoqpit.kernel.api.table import INPUT_UNCERTAIN, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import INPUT_RECOVERY
from qoqpit.kernel.places import (
    PLACES,
    Place,
    PlaceError,
    PlaceState,
    PlaceUnreachableError,
    TerminalSpec,
)
from qoqpit.kernel.ssh_place import SshPlace, Transport
from qoqpit.testing.places import POLISH, read_until
from tests.ssh_place import Computer, GatedEnter, computer, connected, force_shell, script

pytestmark = pytest.mark.anyio
STAND_IN = Path(__file__).with_name("claude_stand_in.py")
WAIT = 8


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


def stand_in(remote: Computer) -> None:
    trusted = {"projects": {str(remote.home): {"hasTrustDialogAccepted": True}}}
    (remote.home / ".claude.json").write_text(json.dumps(trusted))
    launch = shlex.join([sys.executable, "-I", str(STAND_IN)])
    script(remote.bin / "claude", f'exec {launch} "$@"')


async def get_session(kernel: Kernel, id: str, state: str) -> dict[str, Any]:
    async with asyncio.timeout(WAIT):
        while True:
            if (session := kernel.sessions.info(id)).state == state:
                return session.model_dump()
            await asyncio.sleep(0.03)


async def start_sessions(kernel: Kernel) -> list[str]:
    return [await start_session(kernel, name) for name in ("One", "Two")]


async def start_session(kernel: Kernel, name: str) -> str:
    session = await kernel.call(
        "kernel.sessions.create",
        {"place": "ssh-test", "harness": "claude-code", "folder": ".", "name": name},
    )
    id: str = session["id"]
    await get_session(kernel, id, "idle")
    return id


async def conversation(kernel: Kernel, id: str, *messages: str) -> list[str]:
    await kernel.call("kernel.sessions.send", {"id": id, "text": messages[-1]})
    return [event["id"] for event in (await observed_chat(kernel, id, *messages))["events"]]


async def observed_chat(kernel: Kernel, id: str, *messages: str) -> dict[str, Any]:
    expected = [text for message in messages for text in (message, f"Echo: {message}")]
    async with asyncio.timeout(WAIT):
        while True:
            result = await kernel.call("kernel.sessions.chat", {"id": id})
            events = [event for event in result["events"] if event["kind"] == "message"]
            if len(events) >= len(expected):
                assert [event["text"] for event in events] == expected
                return dict(result)
            await asyncio.sleep(0.03)


def client_pids(remote: Computer) -> set[int]:
    return {int(pid) for pid in remote.tmux("list-clients", "-F", "#{client_pid}").splitlines()}


async def worker_pid(place: Place) -> int:
    result = await place.run(["python3", "-c", "import os; print(os.getppid())"], 2)
    return int(result.stdout)


async def command_pid(path: Path) -> int:
    async with asyncio.timeout(WAIT):
        while True:
            if (await asyncio.to_thread(path.exists)) and (
                text := await asyncio.to_thread(path.read_text)
            ):
                return int(text)
            await asyncio.sleep(0.02)


def running(pid: int) -> bool:
    try:
        return bool(Path(f"/proc/{pid}/cmdline").read_bytes())
    except FileNotFoundError:
        return False


async def wait_for_place(place: Place, *, reachable: bool) -> PlaceState:
    async with asyncio.timeout(WAIT):
        while True:
            if (state := await place.state()).reachable == reachable:
                return state
            await asyncio.sleep(0.02)


async def exercise_reconnect(
    kernel: Kernel, place: Any, remote: Computer, sessions: list[str]
) -> None:
    async with AsyncExitStack() as stack:
        began = time.monotonic()
        names = [*sessions, "mailbox"]
        attachments = [await stack.enter_async_context(place.attach(name)) for name in names]
        await asyncio.gather(*(attachment.read() for attachment in attachments))
        attached = (time.monotonic() - began) / len(names)
        first_ids = await conversation(kernel, sessions[0], POLISH)
        await conversation(kernel, sessions[1], "Druga rozmowa")
        began = time.monotonic()
        assert (await place.run(["printf", "%s", POLISH], 2)).stdout == POLISH.encode()
        command = time.monotonic() - began
        assert remote.connections() == 1
        transport = place.transport
        local_pid, remote_pid = transport.process.pid, await worker_pid(place)
        old_clients = client_pids(remote)
        assert len(old_clients) == 3
        status, dropped = await drop(kernel, place, remote, sessions[0])
        assert status["reason"]
        await asyncio.gather(
            *(
                read_until(view, seen)
                for view, seen in zip(
                    attachments,
                    [">", ">", "terminal to zachował"],
                    strict=True,
                )
            )
        )
        assert (await conversation(kernel, sessions[0], POLISH, "Po powrocie"))[:2] == first_ids
        sent = await kernel.call("kernel.sessions.send", {"id": sessions[1], "text": "Też wróciła"})
        assert sent["delivery"] == "delivered"
        await observed_chat(kernel, sessions[1], "Druga rozmowa", "Też wróciła")
        assert remote.connections() == 1
        assert len(client_pids(remote)) == 3
        assert old_clients.isdisjoint(client_pids(remote))
        assert not await asyncio.to_thread(running, local_pid)
        assert not await asyncio.to_thread(running, remote_pid)
        assert not any([await asyncio.to_thread(running, pid) for pid in old_clients])
        assert await worker_pid(place) != remote_pid
        assert remote.log.read_text().count("Accepted publickey") == 2
        sys.stdout.write(f"attach {attached:.3f}s, command {command:.3f}s, drop {dropped:.3f}s\n")


async def drop(
    kernel: Kernel, place: Any, remote: Computer, session: str
) -> tuple[dict[str, Any], float]:
    path = remote.home / "command.pid"
    code = "import os, time; open('command.pid', 'w').write(str(os.getpid())); time.sleep(30)"
    task = asyncio.create_task(place.run(["python3", "-c", code], 30))
    try:
        pid = await command_pid(path)
        began = time.monotonic()
        place.transport.process.kill()
        status = await get_session(kernel, session, "unknown")
        elapsed = time.monotonic() - began
        with pytest.raises(PlaceUnreachableError):
            await task
        async with asyncio.timeout(WAIT):
            while True:
                if not await asyncio.to_thread(running, pid):
                    return status, elapsed
                await asyncio.sleep(0.02)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_three_terminals_two_conversations_share_one_connection_across_a_drop(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in(remote)
    gate = GatedEnter(remote, "Też wróciła", monkeypatch)
    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        sessions = await start_sessions(kernel)
        await place.start(TerminalSpec("mailbox", ["cat"]))
        async with place.attach("mailbox") as view:
            await view.read()
            await view.send("terminal to zachował\r".encode())
            await read_until(view, "terminal to zachował")
        await exercise_reconnect(kernel, place, remote, sessions)
    assert gate.released_by == "output"
    assert remote.connections() == 0
    assert client_pids(remote) == set()


@pytest.mark.parametrize("clear", [False, True], ids=["submit", "recreate"])
async def test_an_enter_without_tmux_confirmation_is_uncertain_and_is_not_replayed(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, clear: bool
) -> None:
    stand_in(remote)
    first, second = "Pierwsza wiadomość", "Druga wiadomość"
    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        id = await start_session(kernel, "Unconfirmed")
        earlier = await conversation(kernel, id, first) if clear else []
        await lose_enter(kernel, id, first, monkeypatch, remote)
        await wait_for_place(place, reachable=True)
        await get_session(kernel, id, "idle")
        sent = await kernel.call("kernel.sessions.send", {"id": id, "text": second})
        assert sent["delivery"] == "queued"
        result = await kernel.call("kernel.sessions.chat", {"id": id})
        assert [event["text"] for event in result["waiting"]] == [first, second]
        assert [event["id"] for event in result["events"]] == earlier
        assert remote.tmux("capture-pane", "-p", "-t", f"={id}:").endswith(first)

        async with place.attach(id) as view:
            if clear:
                await view.send(b"\x15")
                assert not remote.tmux("capture-pane", "-p", "-t", f"={id}:").endswith(first)
                await view.send(first.encode())
            await view.send(b"\r")
        messages = (first, first, second) if clear else (first, second)
        result = await observed_chat(kernel, id, *messages)
        assert result["waiting"] == []
    assert remote.connections() == 0
    assert client_pids(remote) == set()


async def test_a_deferred_enter_without_confirmation_reports_one_notice(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in(remote)
    first, second, third = "Pierwsza wiadomość", "Druga wiadomość", "Trzecia wiadomość"
    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        id = await start_session(kernel, "Deferred")
        await conversation(kernel, id, "Warmup")
        [state_file] = list(remote.home.glob(".local/share/qoqpit/ssh/*/launches/*/state.jsonl"))
        with state_file.open("a") as log:
            append_state(log, "PermissionRequest", ["waiting", "permission"])
            await get_session(kernel, id, "waiting")
            for text in (first, second, third):
                sent = await kernel.call("kernel.sessions.send", {"id": id, "text": text})
                assert sent["delivery"] == "queued"
            with monkeypatch.context() as patch:
                gate = GatedEnter(remote, first, patch, drop=True)
                append_state(log, "PreToolUse", ["working", None])
                async with asyncio.timeout(WAIT):
                    while True:
                        chat = await kernel.call("kernel.sessions.chat", {"id": id})
                        if notices := [e for e in chat["events"] if e["kind"] == "notice"]:
                            break
                        await asyncio.sleep(0.02)
                assert gate.enter_written
                await release_lost_client(gate, remote)
        assert [event["text"] for event in chat["waiting"]] == [first, second, third]
        [notice] = notices
        assert notice["sender"] == {"kind": "kernel", "session": None}
        assert notice["text"] == INPUT_RECOVERY
        await wait_for_place(place, reachable=True)
        assert remote.tmux("capture-pane", "-p", "-t", f"={id}:").endswith(first)
        async with place.attach(id) as view:
            await view.send(b"\x15")
            await view.send(first.encode())
            await view.send(b"\r")
        recovered = await observed_chat(kernel, id, "Warmup", first, second, third)
        assert [e["id"] for e in recovered["events"] if e["kind"] == "notice"] == [notice["id"]]
        assert recovered["waiting"] == []


def append_state(log: TextIO, event: str, state: list[str | None]) -> None:
    log.write(json.dumps({"at": time.time(), "event": event, "state": state}) + "\n")
    log.flush()


async def lose_enter(
    kernel: Kernel, id: str, text: str, monkeypatch: pytest.MonkeyPatch, remote: Computer
) -> None:
    with monkeypatch.context() as patch:
        gate = GatedEnter(remote, text, patch, drop=True)
        with pytest.raises(RpcError) as uncertain:
            await kernel.call("kernel.sessions.send", {"id": id, "text": text})
        assert uncertain.value.code == INPUT_UNCERTAIN
        assert gate.enter_written
        await release_lost_client(gate, remote)


async def release_lost_client(gate: GatedEnter, remote: Computer) -> None:
    async with asyncio.timeout(WAIT):
        while True:
            if not await asyncio.to_thread(client_pids, remote):
                break
            await asyncio.sleep(0.02)
    await gate.release("connection lost")


async def drop_during_drain(
    place: Any, remote: Computer, monkeypatch: pytest.MonkeyPatch, *, cancel: bool
) -> None:
    transport = place.transport
    drain = transport.stdin.drain
    reader_ended = asyncio.Event()

    async def held_drain() -> None:
        await asyncio.shield(transport.reader)
        reader_ended.set()
        if cancel:
            await asyncio.Event().wait()
        await drain()

    with monkeypatch.context() as patch:
        patch.setattr(transport.stdin, "drain", held_drain)
        command = ["sh", "-c", "echo $$ > command.pid; exec sleep 30"]
        request = asyncio.create_task(place.run(command, 30))
        try:
            await command_pid(remote.home / "command.pid")
            transport.process.kill()
            async with asyncio.timeout(WAIT):
                await reader_ended.wait()
                if cancel:
                    assert request.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await request
                else:
                    with pytest.raises(PlaceUnreachableError, match=r"^the SSH connection closed$"):
                        await request
        finally:
            if not request.done():
                request.cancel()
                await asyncio.gather(request, return_exceptions=True)


async def test_typist_cancels_pending_output_before_detaching(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames: list[tuple[int, str, tuple[object, ...]]] = []
    awaiting_output = asyncio.Event()
    send = Transport._send  # noqa: SLF001 - record the frames sent over the real SSH pipe

    def record(transport: Transport, id: int, operation: str, args: tuple[object, ...]) -> None:
        frames.append((id, operation, args))
        if operation == "output":
            awaiting_output.set()
        send(transport, id, operation, args)

    monkeypatch.setattr(Transport, "_send", record)
    async with connected(tmp_path / "kernel", remote) as (kernel, place):
        assert isinstance(place, SshPlace)
        terminal = await place.start(TerminalSpec("mailbox", ["cat"]))
        ref = {"place": "ssh-test", "name": terminal.name}
        await kernel.call("kernel.terminals.send", {**ref, "data": ""})
        typist = kernel.terminals.typists[("ssh-test", terminal.name)]
        task = typist.task
        assert task is not None
        async with asyncio.timeout(WAIT):
            while True:
                await awaiting_output.wait()
                awaiting_output.clear()
                assert place.transport is not None
                pending = place.transport.pending
                if candidates := [
                    (id, args) for id, op, args in frames if op == "output" and id in pending
                ]:
                    [(request, handle)] = candidates
                    break
            typist.close()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert (request, "cancel", ()) in frames
        close = next(id for id, op, args in frames if op == "detach" and args == handle)
        assert frames.index((request, "cancel", ())) < frames.index((close, "detach", handle))
        assert remote.connections() == 1
        assert await place.terminals() == [terminal]
        assert client_pids(remote) == set()


@pytest.mark.parametrize("cancel", [False, True], ids=["drain-error", "cancelled"])
async def test_a_dropped_connection_reports_only_to_the_caller(
    remote: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, cancel: bool
) -> None:
    async with connected(tmp_path / "kernel", remote) as (_, place):
        kept = await place.start(TerminalSpec("kept", ["cat"]))
        await drop_during_drain(place, remote, monkeypatch, cancel=cancel)
        await wait_for_place(place, reachable=True)
        assert await place.terminals() == [kept]
    # Let AnyIO see unhandled exceptions from discarded futures before the test ends.
    gc.collect()


async def test_remote_worker_stops_recovers_and_keeps_its_terminal(
    remote: Computer, tmp_path: Path
) -> None:
    async with connected(tmp_path / "kernel", remote) as (_, place):
        original = await place.start(TerminalSpec("kept", ["cat"]))
        pid = await worker_pid(place)
        began = time.monotonic()
        os.kill(pid, signal.SIGTERM)
        state = await wait_for_place(place, reachable=False)
        assert state.reason
        failed = time.monotonic() - began
        assert failed < 2
        await wait_for_place(place, reachable=True)
        assert [original] == await place.terminals()
        assert remote.connections() == 1
        sys.stdout.write(f"remote stop reported in {failed:.3f}s\n")


async def test_a_refused_key_does_not_affect_other_places(remote: Computer, tmp_path: Path) -> None:
    async with connected(tmp_path / "kernel", remote, refused=True) as (kernel, place):
        refused = kernel.contributions.of(PLACES)["ssh-refused"].implementation
        state = await refused.state()
        assert not state.reachable
        assert "Permission denied (publickey)" in (state.reason or "")
        assert (await place.state()) == PlaceState(reachable=True)
        assert remote.log.read_text().count("Accepted publickey") == 1


async def test_missing_program_and_secrets_are_refused(remote: Computer, tmp_path: Path) -> None:
    async with connected(tmp_path / "kernel", remote) as (_, place):
        with pytest.raises(PlaceError, match="missing-harness is not installed"):
            await place.start(TerminalSpec("missing", ["missing-harness"]))
        with pytest.raises(PlaceError, match="missing-harness is not installed"):
            await place.start(
                TerminalSpec("secret", ["missing-harness"], secrets={"MODEL_KEY": "test-key"})
            )
        assert not await place.terminals()


@pytest.mark.parametrize("missing", ["tmux", "python3"])
async def test_a_missing_remote_prerequisite_is_named(
    remote: Computer, tmp_path: Path, missing: str
) -> None:
    (remote.bin / "sh").symlink_to("/bin/sh")
    python = remote.bin / "python3"
    if missing == "tmux":
        if not python.exists():
            python.symlink_to(sys.executable)
    else:
        python.unlink(missing_ok=True)
    force_shell(tmp_path / "forced", remote.home, str(remote.bin))
    async with connected(tmp_path / "kernel", remote) as (_, place):
        state = await place.state()
        assert not state.reachable
        assert missing + " is not installed" in (state.reason or "")


async def test_kernel_restart_recovers_the_same_remote_sessions(
    remote: Computer, tmp_path: Path
) -> None:
    stand_in(remote)
    folder = tmp_path / "kernel"
    async with connected(folder, remote) as (kernel, place):
        sessions = await start_sessions(kernel)
        sent = await conversation(kernel, sessions[0], "Przed restartem")
        terminals = await place.terminals()
    assert remote.connections() == 0

    restarted = Kernel(folder)
    async with restarted.running():
        again = restarted.contributions.of(PLACES)["ssh-test"].implementation
        assert await again.terminals() == terminals
        await get_session(restarted, sessions[0], "idle")
        events = await conversation(restarted, sessions[0], "Przed restartem", "Po restarcie")
        assert events[:2] == sent
        assert remote.connections() == 1


async def test_a_failed_monitor_does_not_leave_its_ssh_connection(
    remote: Computer, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def fail() -> None:
        raise RuntimeError("test-only-monitor-secret")

    async with connected(tmp_path / "kernel", remote) as (_, place):
        assert (await place.state()).reachable
        ssh: Any = place
        ssh.monitor.cancel()
        await asyncio.wait((ssh.monitor,))
        ssh.monitor = asyncio.create_task(fail())
        await asyncio.wait((ssh.monitor,))

    assert remote.connections() == 0
    assert "plugin ssh-place cleanup failed (RuntimeError)" in caplog.text
    assert "test-only-monitor-secret" not in caplog.text

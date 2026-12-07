"""Recover a pending launch when the worker cannot confirm its terminal or process."""

import base64
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.local_worker import LocalTransport
from qoqpit.testing.fake_harness import FakeHarness
from tests.places import own_tmux
from tests.sessions import IN_A_TERMINAL, refusal
from tests.test_session_end_lost_launch import (
    original_ask,
    pane_pid,
    process_started,
    start_without_reply,
    terminals,
)
from tests.test_sessions_local import running

pytestmark = pytest.mark.anyio


async def test_end_retries_after_an_incomplete_terminal_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    folder = tmp_path / "new project"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with running(data, harness) as (kernel, _):
            target = await start_without_reply(kernel, folder, monkeypatch)
            pid = await pane_pid(socket, target)
            birth = process_started(pid)
            assert birth is not None

            async def incomplete_listing(
                transport: LocalTransport, operation: str, *args: object
            ) -> object:
                listing = await original_ask(transport, operation, *args)
                if operation == "tmux" and args[0] == "list-panes":
                    assert isinstance(listing, str)
                    return listing.rsplit("\t", 1)[0]
                return listing

            ref = {"id": target}
            before = await kernel.call("kernel.sessions.get", ref)
            with monkeypatch.context() as incomplete:
                incomplete.setattr(LocalTransport, "ask", incomplete_listing)
                failed = await refusal(kernel, "kernel.sessions.end", ref)
            assert "the terminal identity could not be read" in failed.data["reason"]
            assert "retry End" in failed.data["reason"]
            assert await kernel.call("kernel.sessions.get", ref) == before
            assert await terminals(kernel) == {target}
            assert process_started(pid) == birth

            ended = await kernel.call("kernel.sessions.end", ref)
            assert ended["state"] == "ended"
            assert await kernel.call("kernel.sessions.get", ref) == ended
            assert not await terminals(kernel)
            assert process_started(pid) is None
            assert await anyio.Path(folder).is_dir()


@pytest.mark.parametrize(
    ("boot_response", "reason"),
    [
        (b"\n", "the worker could not identify its current boot"),
        (
            b"00000000-0000-0000-0000-000000000000\n",
            "the worker is on a different boot from the recorded process",
        ),
    ],
)
async def test_end_keeps_the_session_until_the_worker_can_confirm_the_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boot_response: bytes, reason: str
) -> None:
    data = tmp_path / "data"
    folder = tmp_path / "new project"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with running(data, harness) as (kernel, _):
            target = await start_without_reply(kernel, folder, monkeypatch)
            pid = await pane_pid(socket, target)
            assert process_started(pid) is not None
            stopped = False

            async def lose_boot_after_stop(
                transport: LocalTransport, operation: str, *args: object
            ) -> object:
                nonlocal stopped
                if stopped and operation == "read" and args == ("/proc/sys/kernel/random/boot_id",):
                    return base64.b64encode(boot_response).decode("ascii")
                result = await original_ask(transport, operation, *args)
                if operation == "tmux" and args[0] == "if-shell":
                    assert result == ""
                    stopped = True
                return result

            ref = {"id": target}
            before = await kernel.call("kernel.sessions.get", ref)
            with monkeypatch.context() as boot:
                boot.setattr(LocalTransport, "ask", lose_boot_after_stop)
                failed = await refusal(kernel, "kernel.sessions.end", ref)
            assert reason in failed.data["reason"]
            assert "retry End" in failed.data["reason"]
            assert await kernel.call("kernel.sessions.get", ref) == before
            assert not await terminals(kernel)

            ended = await kernel.call("kernel.sessions.end", ref)
            assert ended["state"] == "ended"
            assert await kernel.call("kernel.sessions.end", ref) == ended
            assert process_started(pid) is None
            assert await anyio.Path(folder).is_dir()

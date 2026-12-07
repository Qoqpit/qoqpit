"""Ending a session whose place started the agent but lost its launch reply."""

import base64
import json
import os
import signal
from contextlib import AsyncExitStack
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.local_worker import LocalTransport
from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.testing.fake_harness import FakeHarness
from tests.places import own_tmux
from tests.sessions import IN_A_TERMINAL, refusal
from tests.test_sessions_local import running
from tests.test_terminals import until

pytestmark = pytest.mark.anyio


async def terminals(kernel: Kernel) -> set[str]:
    listing = await kernel.call("kernel.terminals.list")
    assert next(place for place in listing["places"] if place["id"] == "local")["reachable"]
    return {entry["name"] for entry in listing["terminals"] if entry["place"] == "local"}


async def tmux(socket: Path, *args: str) -> bytes:
    result = await anyio.run_process(
        ["env", "-u", "TMUX", "-u", "TMUX_PANE", "tmux", "-S", socket.name, *args],
        cwd=socket.parent,
    )
    return result.stdout


async def pane_pid(socket: Path, name: str) -> int:
    return int(await tmux(socket, "display-message", "-t", f"={name}:", "-p", "#{pane_pid}"))


def process_started(pid: int) -> str | None:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except (FileNotFoundError, ProcessLookupError):
        return None
    return None if fields[0] == "Z" else fields[19]


async def start_sibling(kernel: Kernel, folder: Path, socket: Path) -> tuple[str, str, int, str]:
    session = await kernel.call(
        "kernel.sessions.create", {"harness": "fake", "place": "local", "folder": str(folder)}
    )
    id: str = session["id"]
    terminal: str = session["terminal"]
    pid = await pane_pid(socket, terminal)
    birth = process_started(pid)
    assert birth is not None
    return id, terminal, pid, birth


async def start_without_reply(kernel: Kernel, folder: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    ask = LocalTransport.ask

    async def lose_start(transport: LocalTransport, operation: str, *args: object) -> object:
        result = await ask(transport, operation, *args)
        if operation == "start":
            assert isinstance(result, int)
            await until(lambda: Path(f"/proc/{result}/comm").read_text().strip() == "sleep")
            raise PlaceUnreachableError("the worker lost the launch reply")
        return result

    with monkeypatch.context() as loss:
        loss.setattr(LocalTransport, "ask", lose_start)
        failed = await refusal(
            kernel,
            "kernel.sessions.create",
            {
                "harness": "fake",
                "place": "local",
                "folder": str(folder),
                "operationKey": "lost-reply",
            },
        )
    assert failed.data["operation"] == "uncertain"
    target: str = failed.data["id"]
    return target


async def refuse_without_witness(kernel: Kernel, id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async def lose_witness(transport: LocalTransport, operation: str, *args: object) -> object:
        if operation == "read" and str(args[0]).endswith("/process.json"):
            raise FileNotFoundError("the launch proof could not be read")
        return await original_ask(transport, operation, *args)

    with monkeypatch.context() as unavailable:
        unavailable.setattr(LocalTransport, "ask", lose_witness)
        failed = await refusal(kernel, "kernel.sessions.end", {"id": id})
    assert "the original launch's process identity is not available" in failed.data["reason"]
    assert "retry End" in failed.data["reason"]
    assert (await kernel.call("kernel.sessions.get", {"id": id}))["state"] != "ended"


async def wait_for_dead_pane(socket: Path, name: str) -> None:
    for _ in range(50):
        if await tmux(socket, "display-message", "-t", f"={name}:", "-p", "#{pane_dead}") == b"1\n":
            return
        await anyio.sleep(0.01)
    pytest.fail("the terminal did not register the agent's exit")


@pytest.mark.parametrize("when", ["immediately", "after-restart", "after-agent-exits"])
async def test_end_confirms_the_agent_and_preserves_a_sibling_after_a_lost_launch_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    data = tmp_path / "data"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    params = {"harness": "fake", "place": "local", "folder": str(tmp_path)}

    with own_tmux(data) as socket:
        async with AsyncExitStack() as kernel_scope:
            kernel, _ = await kernel_scope.enter_async_context(running(data, harness))
            sibling = await kernel.call("kernel.sessions.create", params)
            target = await start_without_reply(kernel, tmp_path, monkeypatch)
            live = await terminals(kernel)
            assert live == {target, sibling["terminal"]}
            target_pid = await pane_pid(socket, target)
            sibling_pid = await pane_pid(socket, sibling["terminal"])
            await until(lambda: Path(f"/proc/{target_pid}/comm").read_text().strip() == "sleep")
            await until(lambda: Path(f"/proc/{sibling_pid}/comm").read_text().strip() == "sleep")
            started, sibling_started = process_started(target_pid), process_started(sibling_pid)
            assert started is not None
            assert sibling_started is not None

            if when == "after-restart":
                await kernel_scope.aclose()
                kernel, _ = await kernel_scope.enter_async_context(running(data, harness))
                await refuse_without_witness(kernel, target, monkeypatch)
                assert await terminals(kernel) == live
                assert process_started(target_pid) == started
                assert process_started(sibling_pid) == sibling_started
            if when == "after-agent-exits":
                os.kill(target_pid, signal.SIGTERM)
                await until(lambda: process_started(target_pid) is None)
                await wait_for_dead_pane(socket, target)
                assert await terminals(kernel) == live

            ref = {"id": target}
            ended = await kernel.call("kernel.sessions.end", ref)
            repeated = await kernel.call("kernel.sessions.end", ref)
            state = await kernel.call("kernel.sessions.get", ref)
            assert ended == repeated == state
            assert state["state"] == "ended"
            assert (await terminals(kernel), process_started(target_pid)) == (
                {sibling["terminal"]},
                None,
            )
            assert await pane_pid(socket, sibling["terminal"]) == sibling_pid
            assert process_started(sibling_pid) == sibling_started

            sibling_ref = {"id": sibling["id"]}
            normal = await kernel.call("kernel.sessions.end", sibling_ref)
            assert normal["state"] == "ended"
            assert not await terminals(kernel)
            await until(lambda: process_started(sibling_pid) is None)


async def test_end_refuses_a_same_named_terminal_without_launch_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with running(data, harness) as (kernel, _):
            target = await start_without_reply(kernel, tmp_path, monkeypatch)
            target_pid = await pane_pid(socket, target)
            started = process_started(target_pid)
            assert started is not None
            await tmux(socket, "rename-session", "-t", f"={target}", "original")
            replacement = {"place": "local", "name": target}
            await kernel.call("kernel.terminals.start", {**replacement, "command": ["sleep", "60"]})
            replacement_pid = await pane_pid(socket, target)
            replacement_started = process_started(replacement_pid)
            assert replacement_started is not None
            assert replacement_pid != target_pid

            ref = {"id": target}
            before = await kernel.call("kernel.sessions.get", ref)
            refused = await refusal(kernel, "kernel.sessions.end", ref)
            assert "the session's own terminal could not be identified" in refused.data["reason"]
            assert "retry End" in refused.data["reason"]
            assert await kernel.call("kernel.sessions.get", ref) == before
            assert await terminals(kernel) == {"original", target}
            assert process_started(target_pid) == started
            assert process_started(replacement_pid) == replacement_started

            await kernel.call("kernel.terminals.end", replacement)
            await tmux(socket, "rename-session", "-t", "=original", target)
            assert (await kernel.call("kernel.sessions.end", ref))["state"] == "ended"
            assert not await terminals(kernel)
            assert process_started(target_pid) is None


@pytest.mark.parametrize(
    ("read_path", "observed", "reason"),
    [
        (
            "/proc/sys/kernel/random/boot_id",
            b"00000000-0000-0000-0000-000000000000\n",
            "the worker is on a different boot from the recorded process",
        ),
        (
            "/proc/{pid}/stat",
            b"truncated process information",
            "the worker could not read the agent's process identity",
        ),
    ],
)
async def test_end_preserves_the_agent_until_the_worker_can_verify_its_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_path: str, observed: bytes, reason: str
) -> None:
    data = tmp_path / "data"
    folder = tmp_path / "new project" / "nested"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with running(data, harness) as (kernel, _):
            target = await start_without_reply(kernel, folder, monkeypatch)
            pid = await pane_pid(socket, target)
            birth = process_started(pid)
            assert birth is not None
            cwd = await anyio.Path(f"/proc/{pid}/cwd").resolve(strict=True)
            assert cwd == await anyio.Path(folder).resolve()
            path = read_path.format(pid=pid)

            async def read_unverifiable(
                transport: LocalTransport, operation: str, *args: object
            ) -> object:
                if operation == "read" and args == (path,):
                    return base64.b64encode(observed).decode("ascii")
                return await original_ask(transport, operation, *args)

            ref = {"id": target}
            before = await kernel.call("kernel.sessions.get", ref)
            with monkeypatch.context() as unreadable:
                unreadable.setattr(LocalTransport, "ask", read_unverifiable)
                error = await refusal(kernel, "kernel.sessions.end", ref)
            assert reason in error.data["reason"]
            assert "retry End" in error.data["reason"]
            assert await kernel.call("kernel.sessions.get", ref) == before
            assert await terminals(kernel) == {target}
            assert process_started(pid) == birth

            ended = await kernel.call("kernel.sessions.end", ref)
            assert ended["state"] == "ended"
            assert await kernel.call("kernel.sessions.end", ref) == ended
            assert not await terminals(kernel)
            assert process_started(pid) is None
            assert await anyio.Path(folder).is_dir()


async def test_end_confirms_a_stopped_agent_after_its_only_terminal_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with running(data, harness) as (kernel, _):
            target = await start_without_reply(kernel, tmp_path, monkeypatch)
            pid = await pane_pid(socket, target)
            server = int(await tmux(socket, "display-message", "-t", f"={target}:", "-p", "#{pid}"))
            assert process_started(pid) is not None
            assert process_started(server) is not None
            ref = {"id": target}
            assert (await kernel.call("kernel.sessions.get", ref))["state"] != "ended"

            await tmux(socket, "kill-session", "-t", f"={target}")
            await until(lambda: process_started(pid) is None and process_started(server) is None)

            ended = await kernel.call("kernel.sessions.end", ref)
            assert ended["state"] == "ended"
            assert await kernel.call("kernel.sessions.get", ref) == ended
            assert not await terminals(kernel)


async def lose_terminal_listing(transport: LocalTransport, operation: str, *args: object) -> object:
    if operation == "tmux" and args[0] == "list-panes":
        raise PlaceUnreachableError("the worker is unavailable")
    return await original_ask(transport, operation, *args)


original_ask = LocalTransport.ask


async def test_end_can_be_retried_after_restart_if_the_process_survives_its_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with running(data, harness) as (kernel, _):
            sibling_id, sibling_terminal, sibling_pid, sibling_birth = await start_sibling(
                kernel, tmp_path, socket
            )
            harness.program = ["sh", "-c", "trap '' HUP; touch ready; exec sleep 60"]
            target = await start_without_reply(kernel, tmp_path, monkeypatch)
            pid = await pane_pid(socket, target)
            birth = process_started(pid)
            assert birth is not None
            ref = {"id": target}
            await until((tmp_path / "ready").exists)

            try:
                error = await refusal(kernel, "kernel.sessions.end", ref)
                assert "the agent process is still running" in error.data["reason"]
                assert "retry End" in error.data["reason"]
                assert (await kernel.call("kernel.sessions.get", ref))["state"] != "ended"
                assert await terminals(kernel) == {sibling_terminal}
                assert process_started(pid) == birth
            finally:
                if process_started(pid) == birth:
                    os.kill(pid, signal.SIGTERM)
                await until(lambda: process_started(pid) != birth)

        async with running(data, harness) as (kernel, _):
            assert await terminals(kernel) == {sibling_terminal}
            assert process_started(pid) is None
            with monkeypatch.context() as outage:
                outage.setattr(LocalTransport, "ask", lose_terminal_listing)
                lost = await refusal(kernel, "kernel.sessions.end", ref)
                assert "the worker is unavailable" in lost.data["reason"]
                assert (await kernel.call("kernel.sessions.get", ref))["state"] != "ended"
            ended = await kernel.call("kernel.sessions.end", ref)
            assert ended["state"] == "ended"
            assert await kernel.call("kernel.sessions.end", ref) == ended
            assert await kernel.call("kernel.sessions.get", ref) == ended
            assert await terminals(kernel) == {sibling_terminal}
            assert await pane_pid(socket, sibling_terminal) == sibling_pid
            assert process_started(sibling_pid) == sibling_birth
            await kernel.call("kernel.sessions.end", {"id": sibling_id})


@pytest.mark.parametrize("has_old_marker", [False, True])
async def test_older_unverified_launch_leaves_an_actionable_manual_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, has_old_marker: bool
) -> None:
    data = tmp_path / "data"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with running(data, harness) as (kernel, _):
            target = await start_without_reply(kernel, tmp_path, monkeypatch)
            pid = await pane_pid(socket, target)
            birth = process_started(pid)
            assert birth is not None

        kept = data / "sessions.json"
        saved = json.loads(kept.read_text())
        pending = saved["sessions"][0].pop("pendingTerminal")
        if has_old_marker:
            saved["sessions"][0]["pendingTerminal"] = {"owner": pending["owner"], "process": None}
        kept.write_text(json.dumps(saved))

        async with running(data, harness) as (kernel, _):
            ref = {"id": target}
            error = await refusal(kernel, "kernel.sessions.end", ref)
            assert (
                "Find and stop the original agent directly on its computer" in error.data["reason"]
            )
            assert "The session record is kept" in error.data["reason"]
            assert "retry End" not in error.data["reason"]
            assert (await kernel.call("kernel.sessions.get", ref))["state"] != "ended"
            assert process_started(pid) == birth
            assert await terminals(kernel) == {target}
            await kernel.call("kernel.terminals.end", {"place": "local", "name": target})
            await until(lambda: process_started(pid) is None)
            assert not await terminals(kernel)
            assert (await kernel.call("kernel.sessions.get", ref))["state"] != "ended"


async def test_end_refuses_until_it_can_distinguish_the_only_pane_of_the_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with running(data, harness) as (kernel, _):
            target = await start_without_reply(kernel, tmp_path, monkeypatch)
            target_pid = await pane_pid(socket, target)
            extra = (
                (
                    await tmux(
                        socket,
                        "split-window",
                        "-d",
                        "-P",
                        "-F",
                        "#{pane_id} #{pane_pid}",
                        "-t",
                        f"={target}:",
                        "exec sleep 60",
                    )
                )
                .decode()
                .split()
            )
            pane, pid = extra[0], int(extra[1])
            target_birth, extra_birth = process_started(target_pid), process_started(pid)
            assert target_birth is not None
            assert extra_birth is not None

            ref = {"id": target}
            error = await refusal(kernel, "kernel.sessions.end", ref)
            assert "the terminal layout changed" in error.data["reason"]
            assert (await kernel.call("kernel.sessions.get", ref))["state"] != "ended"
            assert process_started(target_pid) == target_birth
            assert process_started(pid) == extra_birth

            await tmux(socket, "kill-pane", "-t", pane)
            assert (await kernel.call("kernel.sessions.end", ref))["state"] == "ended"
            assert not await terminals(kernel)
            assert process_started(target_pid) is None


@pytest.mark.parametrize("when", ["during-end", "before-end", "after-restart"])
async def test_end_does_not_close_a_restarted_pane_with_the_old_launch_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    data = tmp_path / "data"
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "exec sleep 60"]
    with own_tmux(data) as socket:
        async with AsyncExitStack() as kernel_scope:
            kernel, _ = await kernel_scope.enter_async_context(running(data, harness))
            sibling_id, sibling_terminal, sibling_pid, sibling_birth = await start_sibling(
                kernel, tmp_path, socket
            )
            target = await start_without_reply(kernel, tmp_path, monkeypatch)
            old_pid = await pane_pid(socket, target)
            old_birth = process_started(old_pid)
            assert old_birth is not None

            async def respawn() -> None:
                await tmux(socket, "respawn-pane", "-k", "-t", f"={target}:", "exec sleep 60")

            async def respawn_before_stop(
                transport: LocalTransport, operation: str, *args: object
            ) -> object:
                if operation == "tmux" and args[0] == "if-shell":
                    await respawn()
                return await original_ask(transport, operation, *args)

            ref = {"id": target}
            if when == "after-restart":
                await kernel_scope.aclose()
                kernel, _ = await kernel_scope.enter_async_context(running(data, harness))

            if when == "during-end":
                with monkeypatch.context() as race:
                    race.setattr(LocalTransport, "ask", respawn_before_stop)
                    refused = await refusal(kernel, "kernel.sessions.end", ref)
                assert "the terminal changed before it could be ended" in refused.data["reason"]
            else:
                await respawn()
                refused = await refusal(kernel, "kernel.sessions.end", ref)
                assert "the terminal's process changed" in refused.data["reason"]
            await until(lambda: process_started(old_pid) != old_birth)
            new_pid = await pane_pid(socket, target)
            assert new_pid != old_pid
            new_birth = process_started(new_pid)
            assert new_birth is not None

            refused_again = await refusal(kernel, "kernel.sessions.end", ref)
            assert "the terminal's process changed" in refused_again.data["reason"]
            assert (await kernel.call("kernel.sessions.get", ref))["state"] != "ended"
            assert await terminals(kernel) == {sibling_terminal, target}
            assert process_started(new_pid) == new_birth
            assert process_started(sibling_pid) == sibling_birth

            await kernel.call("kernel.terminals.end", {"place": "local", "name": target})
            await until(lambda: process_started(new_pid) != new_birth)
            ended = await kernel.call("kernel.sessions.end", ref)
            assert ended["state"] == "ended"
            assert await kernel.call("kernel.sessions.end", ref) == ended
            assert await terminals(kernel) == {sibling_terminal}
            assert process_started(sibling_pid) == sibling_birth
            await kernel.call("kernel.sessions.end", {"id": sibling_id})

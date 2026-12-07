"""Remove one waiting message through each built-in CLI's real terminal."""

import json
import os
import shlex
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.api.table import INPUT_UNCERTAIN, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES, Attachment, InputUncertainError, Place
from tests.codex import stand_in as codex_program
from tests.copilot_stand_in import stand_in as copilot_program
from tests.places import own_tmux
from tests.ssh_place import Computer, append_state, computer, connected, force_shell, script
from tests.test_codex_local import call, chat, state
from tests.test_ssh_place import drop, wait_for_place

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]
MESSAGE = "The same queued message"


def programs(program_bin: Path, folder: Path) -> None:
    codex_program(program_bin)
    copilot_program(program_bin)
    claude = Path(__file__).with_name("claude_stand_in.py")
    launch = shlex.join([sys.executable, "-I", str(claude)])
    script(program_bin / "claude", f'exec {launch} "$@"')
    trusted = {"projects": {str(folder): {"hasTrustDialogAccepted": True}}}
    (folder / ".claude.json").write_text(json.dumps(trusted))
    (folder / ".codex").mkdir()
    (folder / ".codex" / "keyring.fixture").touch()


@dataclass(frozen=True)
class Machine:
    kernel: Kernel
    place: Place
    folder: Path
    files: Path
    remote: Computer | None = None


@dataclass(frozen=True)
class ConfiguredMachine:
    data: Path
    folder: Path
    remote: Computer | None = None

    @asynccontextmanager
    async def running(self) -> AsyncIterator[Machine]:
        if self.remote is not None:
            async with connected(self.data, self.remote) as (kernel, place):
                yield Machine(kernel, place, self.folder, self.folder, self.remote)
        else:
            kernel = Kernel(self.data)
            async with kernel.running():
                place = kernel.contributions.of(PLACES)["local"].implementation
                yield Machine(kernel, place, self.folder, self.data)


@contextmanager
def configured_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, ssh: bool
) -> Iterator[ConfiguredMachine]:
    data = tmp_path / "data"
    if ssh:
        with computer(tmp_path, monkeypatch) as remote:
            programs(remote.bin, remote.home)
            keys = f"QOQPIT_FIXTURE_UNFRAMED_KEYS={remote.home / 'keys.hex'}"
            force_shell(tmp_path / "forced", remote.home, f"{remote.bin}:{os.defpath}", keys)
            yield ConfiguredMachine(data, remote.home, remote)
    else:
        folder, program_bin = Path.home(), tmp_path / "bin"
        program_bin.mkdir()
        programs(program_bin, folder)
        monkeypatch.setenv("PATH", f"{program_bin}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(folder / "keys.hex"))
        with own_tmux(data):
            yield ConfiguredMachine(data, folder)


@asynccontextmanager
async def machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, ssh: bool
) -> AsyncIterator[Machine]:
    with configured_machine(tmp_path, monkeypatch, ssh=ssh) as prepared:
        async with prepared.running() as host:
            yield host


async def press(machine: Machine, terminal: str, data: bytes) -> None:
    async with machine.place.attach(terminal) as client:
        await client.send(data)


def lose_enter(patch: pytest.MonkeyPatch, place: Place) -> None:
    attach = place.attach

    @asynccontextmanager
    async def lose_confirmation(name: str) -> AsyncIterator[Attachment]:
        async with attach(name) as terminal:
            send = terminal.send

            async def accept_paste(data: bytes) -> None:
                if data == b"\r":
                    raise InputUncertainError("synthetic loss of the Enter acknowledgement")
                await send(data)

            with patch.context() as one_attachment:
                one_attachment.setattr(terminal, "send", accept_paste)
                yield terminal

    patch.setattr(place, "attach", lose_confirmation)


async def pause(
    machine: Machine, harness: str, session: dict[str, Any]
) -> Callable[[], Awaitable[None]]:
    kernel, id, terminal = machine.kernel, session["id"], session["terminal"]
    if harness == "codex":
        await press(machine, terminal, b"\x10")

        async def continue_codex() -> None:
            await press(machine, terminal, b"y")

        return continue_codex
    if harness == "claude-code":
        [hook] = machine.files.rglob("state.jsonl")
        with hook.open("a") as log:
            append_state(log, "PermissionRequest", ["waiting", "permission"])

        async def continue_claude() -> None:
            with hook.open("a") as log:
                append_state(log, "Stop", ["idle", None])

        return continue_claude
    await call(kernel, "kernel.sessions.send", id=id, text="permission")

    async def continue_copilot() -> None:
        await call(kernel, "kernel.sessions.stop", id=id)

    return continue_copilot


@pytest.mark.parametrize("ssh", [False, True], ids=["local", "loopback"])
@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_removing_one_identical_waiting_message_only_delivers_the_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str, *, ssh: bool
) -> None:
    async with machine(tmp_path, monkeypatch, ssh=ssh) as host:
        kernel, place = host.kernel, host.place
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness=harness,
            place=place.id,
            folder=str(host.folder),
        )
        id = session["id"]
        await call(kernel, "kernel.sessions.send", id=id, text="Warmup")
        before = await chat(kernel, id, 2, messages_only=True)
        await state(kernel, id, "idle")
        resume = await pause(host, harness, session)
        assert (await state(kernel, id, "waiting"))["waitingFor"] == "permission"
        if harness == "copilot":
            recorded = await chat(kernel, id, len(before) + 1, messages_only=True)
            assert recorded == [*before, ("person", "permission")]
        first, second = [
            await call(kernel, "kernel.sessions.send", id=id, text=MESSAGE) for _ in range(2)
        ]
        assert first["delivery"] == second["delivery"] == "queued"
        removed = await call(
            kernel, "kernel.sessions.removeWaiting", id=id, event=first["event"]["id"]
        )
        assert removed["outcome"] == "removed"
        if host.remote is not None:
            await drop(kernel, place, host.remote, id)
            await wait_for_place(place, reachable=True)
        after = await call(kernel, "kernel.sessions.chat", id=id)
        assert after["waiting"] == [second["event"]]
        await resume()
        await state(kernel, id, "idle")
        extra_turn = [("person", "permission")] if harness == "copilot" else []
        expected = [*before, *extra_turn, ("person", MESSAGE), ("agent", f"Echo: {MESSAGE}")]
        assert await chat(kernel, id, len(expected), messages_only=True) == expected
        await state(kernel, id, "idle")
        taken = await call(
            kernel, "kernel.sessions.removeWaiting", id=id, event=second["event"]["id"]
        )
        assert taken == {"outcome": "alreadyTaken", "reason": "The agent already has the message."}
        assert await chat(kernel, id, len(expected), messages_only=True) == expected
        await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize("ssh", [False, True], ids=["local", "loopback"])
@pytest.mark.parametrize("harness", ["claude-code", "codex", "copilot"])
async def test_removing_an_unconfirmed_message_after_clearing_the_draft_releases_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str, *, ssh: bool
) -> None:
    async with machine(tmp_path, monkeypatch, ssh=ssh) as host:
        kernel, place = host.kernel, host.place
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness=harness,
            place=place.id,
            folder=str(host.folder),
        )
        id, terminal = session["id"], session["terminal"]
        await call(kernel, "kernel.sessions.send", id=id, text="Warmup")
        before = await chat(kernel, id, 2, messages_only=True)
        await state(kernel, id, "idle")
        with monkeypatch.context() as patch:
            lose_enter(patch, place)
            with pytest.raises(RpcError) as lost:
                await call(kernel, "kernel.sessions.send", id=id, text="First draft")
            assert lost.value.code == INPUT_UNCERTAIN
        queued = await call(kernel, "kernel.sessions.send", id=id, text="Following turn")
        assert queued["delivery"] == "queued"
        first, second = (await call(kernel, "kernel.sessions.chat", id=id))["waiting"]
        assert (first["text"], first["uncertain"]) == ("First draft", True)
        assert second == queued["event"]
        if host.remote is not None:
            await drop(kernel, place, host.remote, id)
            await wait_for_place(place, reachable=True)
        await press(host, terminal, b"\x15")
        removed = await call(kernel, "kernel.sessions.removeWaiting", id=id, event=first["id"])
        assert removed["outcome"] == "removed"
        expected = [*before, ("person", "Following turn"), ("agent", "Echo: Following turn")]
        assert await chat(kernel, id, len(expected), messages_only=True) == expected
        assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == []
        await call(kernel, "kernel.sessions.end", id=id)

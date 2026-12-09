"""A disposable SSH computer on loopback with only synthetic keys and files."""

import asyncio
import base64
import getpass
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

import pytest
from coverage import Coverage

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES, Place
from qoqpit.kernel.ssh_transport import Transport
from qoqpit.kernel.tmux import TmuxAttachment
from tests.kernel import free_listener

ALIAS = "qoqpit-test"
PORT_TRIES = 5
SETTING = "ssh-place.hosts"


def append_state(log: TextIO, event: str, state: list[str | None]) -> None:
    log.write(json.dumps({"at": time.time(), "event": event, "state": state}) + "\n")
    log.flush()


def key(path: Path) -> str:
    ssh_keygen = shutil.which("ssh-keygen")
    assert ssh_keygen is not None
    subprocess.run([ssh_keygen, "-q", "-t", "ed25519", "-N", "", "-f", path], check=True)
    return path.with_suffix(".pub").read_text()


def script(path: Path, text: str) -> None:
    path.write_text(f"#!/bin/sh\n{text}\n")
    path.chmod(0o700)


def track_worker(folder: Path) -> None:
    if Coverage.current() is not None:
        entry = Path(__file__).with_name("ssh_python.py").resolve()
        script(folder / "python3", f'exec {shlex.join([sys.executable, "-I", str(entry)])} "$@"')


def force_shell(path: Path, home: Path, search: str, *environment: str) -> None:
    clean = shlex.join(["env", "-i", f"HOME={home}", f"PATH={search}", *environment])
    script(
        path,
        f"""{clean} /bin/sh -c 'cd "$HOME" && exec /bin/sh -c "$1"' run "$SSH_ORIGINAL_COMMAND" """,
    )


@dataclass(frozen=True)
class Computer:
    home: Path
    bin: Path
    port: int
    log: Path

    def connections(self) -> int:
        """SSH clients connected to this computer's sshd, counted at the clients' end.

        A socket elsewhere with the sshd's port number as its own local port, at another
        address, is not a connection to it, and a client's end stops being established when
        its process closes it, while the sshd's end only follows once the close reaches it."""
        loopback = int.from_bytes(socket.inet_aton("127.0.0.1"), sys.byteorder)
        sshd = f"{loopback:08X}:{self.port:04X}"
        return sum(
            peer == sshd and status == "01"
            for _, _, peer, status, *_ in (
                line.split() for line in Path("/proc/net/tcp").read_text().splitlines()[1:]
            )
        )

    def client_pids(self, target: str | None = None) -> set[int]:
        scope = ("-t", target) if target is not None else ()
        return {
            int(pid)
            for pid in self.tmux("list-clients", *scope, "-F", "#{client_pid}").splitlines()
        }

    def tmux(self, *args: str, time_limit: float | None = None) -> str:
        tmux = shutil.which("tmux")
        assert tmux is not None
        roots = self.home.glob(".local/share/qoqpit/ssh/*")
        for root in roots:
            if (root / "tmux.sock").exists():
                result = subprocess.run(
                    [tmux, "-u", "-S", "tmux.sock", *args],
                    cwd=root,
                    env={"HOME": str(self.home), "PATH": os.defpath, "LANG": "C.UTF-8"},
                    capture_output=True,
                    text=True,
                    timeout=time_limit,
                    check=False,
                )
                return result.stdout.strip()
        return ""


class GatedEnter:
    """Hold the real Enter in tmux's queue after the draft capture has completed."""

    def __init__(
        self, remote: Computer, text: str, monkeypatch: pytest.MonkeyPatch, *, drop: bool = False
    ) -> None:
        self.remote, self.keys, self.drop = remote, text.encode().hex(" "), drop
        self.handle: str | None = None
        self.target: str | None = None
        self.channel: str | None = None
        self.clients: set[int] = set()
        self.enter_written = False
        self.reply_read = False
        request = Transport.ask
        command = TmuxAttachment._command  # noqa: SLF001 - inject while the sending lock is held

        async def ask(transport: Transport, operation: str, *args: object) -> Any:
            if operation == "input":
                handle, encoded = args
                line = base64.b64decode(str(encoded)).decode().strip()
                keys = line.partition(" -H ")[2]
                if keys == self.keys:
                    self.handle, self.target = str(handle), line.split()[2]
                if (
                    keys == "0d"
                    and handle == self.handle
                    and self.channel
                    and not self.enter_written
                ):
                    result = await request(transport, operation, *args)
                    self.enter_written = True
                    if self.drop:
                        transport.process.kill()
                        await transport.reader
                    else:
                        await self.release()
                    return result
            return await request(transport, operation, *args)

        async def hold(client: TmuxAttachment, line: str) -> list[bytes]:
            if (
                self.target is None
                or line != f"send-keys -t {self.target} -H 0d"
                or self.enter_written
            ):
                return await command(client, line)
            target = self.target.removeprefix("=").removesuffix(":")
            self.clients = await asyncio.to_thread(self.remote.client_pids, target)
            assert self.clients
            self.channel = f"test-enter-{self.handle}"
            await command(client, f"wait-for {self.channel}")
            try:
                result = await command(client, line)
            finally:
                if not self.enter_written:
                    await self.release()
            self.reply_read = True
            return result

        monkeypatch.setattr(Transport, "ask", ask)
        monkeypatch.setattr(TmuxAttachment, "_command", hold)

    async def release(self) -> None:
        assert self.channel is not None
        await asyncio.to_thread(self.remote.tmux, "wait-for", "-S", self.channel, time_limit=3)


async def wait_for_screen_tail(
    remote: Computer, id: str, lines: list[str], time_limit: float
) -> None:
    async with asyncio.timeout(time_limit):
        while True:
            screen = await asyncio.to_thread(remote.tmux, "capture-pane", "-p", "-t", f"={id}:")
            if screen.splitlines()[-len(lines) :] == lines:
                return
            await asyncio.sleep(0.02)


async def wait_for_warmup_stop(
    remote: Computer, kernel: Kernel, id: str, time_limit: float
) -> Path:
    await wait_for_screen_tail(remote, id, ["Echo: Warmup", ">"], time_limit)
    [log] = list(remote.home.glob(f".local/share/qoqpit/ssh/*/launches/{id}/state.jsonl"))
    async with asyncio.timeout(time_limit):
        while True:
            records = log.read_text().split("\n")[:-1]
            if any(json.loads(record)["event"] == "Stop" for record in records):
                session = await kernel.call("kernel.sessions.get", {"id": id})
                if session["state"] == "idle":
                    return log
            await asyncio.sleep(0.02)


async def wait_for_lost_client(gate: GatedEnter, remote: Computer, time_limit: float) -> None:
    assert gate.enter_written
    assert not gate.reply_read
    async with asyncio.timeout(time_limit):
        while True:
            if gate.clients.isdisjoint(await asyncio.to_thread(remote.client_pids)):
                break
            await asyncio.sleep(0.02)
    await gate.release()


def config(folder: Path, port: int, forced: Path) -> Path:
    path = folder / "sshd_config"
    path.write_text(
        f"Port {port}\n"
        "ListenAddress 127.0.0.1\n"
        f"HostKey {folder / 'host'}\n"
        f"AuthorizedKeysFile {folder / 'accepted'}\n"
        f"PidFile {folder / 'pid'}\n"
        "StrictModes no\n"
        "UsePAM no\n"
        "PasswordAuthentication no\n"
        "KbdInteractiveAuthentication no\n"
        "PermitUserRC no\n"
        "PermitRootLogin prohibit-password\n"
        "DisableForwarding yes\n"
        f"ForceCommand {shlex.quote(str(forced))}\n"
    )
    return path


def client(folder: Path, port: int, ssh: str) -> Path:
    path = folder / "ssh_config"
    path.write_text(
        f"Host {ALIAS} qoqpit-refused\n"
        "    HostName 127.0.0.1\n"
        f"    Port {port}\n"
        f"    User {getpass.getuser()}\n"
        f"    UserKnownHostsFile {folder / 'known'}\n"
        "    GlobalKnownHostsFile /dev/null\n"
        "    IdentityAgent none\n"
        "    IdentitiesOnly yes\n"
        f"Host {ALIAS}\n"
        f"    IdentityFile {folder / 'wanted'}\n"
        "Host qoqpit-refused\n"
        f"    IdentityFile {folder / 'refused'}\n"
    )
    wrapper = folder / "client"
    wrapper.mkdir()
    script(wrapper / "ssh", f'exec {shlex.join([ssh, "-F", str(path)])} "$@"')
    return wrapper


def ready(daemon: subprocess.Popen[bytes], log: Path) -> bool:
    """Whether the sshd listens; false when another process bound its port first."""
    until = time.monotonic() + 3
    while daemon.poll() is None and time.monotonic() < until:
        if "Server listening" in log.read_text():
            return True
        time.sleep(0.02)
    if daemon.poll() is not None and "Address already in use" in log.read_text():
        return False
    pytest.fail(log.read_text())


@contextmanager
def listening(sshd: str, folder: Path, forced: Path) -> Iterator[tuple[int, Path]]:
    """An sshd on a free loopback port, and its log. The port is free when it is chosen, but
    another test may bind it before the sshd does: the sshd then starts on another one."""
    log = folder / "sshd.log"
    for _ in range(PORT_TRIES):
        with free_listener() as (_, port):
            pass
        settings = config(folder, port, forced)
        with (
            log.open("wb") as errors,
            subprocess.Popen(
                [sshd, "-D", "-e", "-f", settings], stderr=errors, stdin=subprocess.DEVNULL
            ) as daemon,
        ):
            try:
                if not ready(daemon, log):
                    continue
                yield port, log
                return
            finally:
                daemon.terminate()
    pytest.fail(f"another process took each of {PORT_TRIES} free ports before the sshd")


@contextmanager
def computer(
    folder: Path, monkeypatch: pytest.MonkeyPatch, *, ssh_client: str | None = None
) -> Iterator[Computer]:
    sshd = os.environ.get("QOQPIT_TEST_SSHD") or shutil.which("sshd")
    ssh = ssh_client or shutil.which("ssh")
    if sshd is None or ssh is None:
        pytest.skip("OpenSSH client and server are required for the SSH tests")
    home, remote_bin = folder / "home", folder / "remote-bin"
    home.mkdir()
    remote_bin.mkdir()
    track_worker(remote_bin)
    host = key(folder / "host")
    (folder / "accepted").write_text(key(folder / "wanted"))
    key(folder / "refused")
    forced = folder / "forced"
    force_shell(forced, home, f"{remote_bin}:{os.defpath}")
    with listening(sshd, folder, forced) as (port, log):
        (folder / "known").write_text(f"[127.0.0.1]:{port} {host}")
        wrapper = client(folder, port, ssh)
        monkeypatch.setenv("PATH", f"{wrapper}{os.pathsep}{os.environ['PATH']}")
        machine = Computer(home, remote_bin, port, log)
        try:
            yield machine
        finally:
            if pid := machine.tmux("display-message", "-p", "#{pid}"):
                with suppress(ProcessLookupError):
                    os.kill(int(pid), signal.SIGTERM)


@asynccontextmanager
async def connected(
    folder: Path, machine: Computer, *, refused: bool = False, starting_folder: Path | None = None
) -> AsyncIterator[tuple[Kernel, Place]]:
    kernel = Kernel(folder)
    await kernel.start()
    hosts = [
        {
            "id": "test",
            "name": "SSH test",
            "host": ALIAS,
            "folder": str(starting_folder or machine.home),
        }
    ]
    if refused:
        hosts.append({"id": "refused", "name": "Wrong key", "host": "qoqpit-refused"})
    await kernel.settings.write(SETTING, value=json.dumps(hosts))
    await kernel.plugins.disable("ssh-place")
    await kernel.plugins.enable("ssh-place")
    async with kernel.running():
        yield kernel, kernel.contributions.of(PLACES)["ssh-test"].implementation

"""A browser and a synthetic harness on local tmux and private loopback SSH."""

import base64
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from playwright.sync_api import Browser, WebSocket, expect
from websockets.sync.client import ClientConnection, connect

from qoqpit.kernel.places import PLACES
from qoqpit.kernel.ssh_place import SshPlace
from qoqpit.kernel.ssh_transport import Control
from qoqpit.testing.fake_harness import FakeHarness
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.places import socket_of
from tests.ssh_place import ALIAS, SETTING, computer, script
from tests.test_page_terminal import shell

STAND_IN = Path(__file__).with_name("claude_stand_in.py")


@dataclass(frozen=True)
class Machine:
    place: str
    home: Path
    tmux: Callable[..., str]


def stand_in(home: Path, programs: Path) -> None:
    trusted = {"projects": {str(home): {"hasTrustDialogAccepted": True}}}
    (home / ".claude.json").write_text(json.dumps(trusted))
    launch = shlex.join([sys.executable, "-I", str(STAND_IN)])
    script(programs / "claude", f'exec {launch} "$@"')


def local_tmux(socket: Path, *args: str) -> str:
    if not socket.exists():
        return ""
    tmux = shutil.which("tmux")
    assert tmux is not None
    return subprocess.run(
        [tmux, "-u", "-S", socket.name, *args],
        cwd=socket.parent,
        check=True,
        text=True,
        capture_output=True,
        timeout=5,
    ).stdout.strip()


@contextmanager
def running_machine(
    place: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: FakeHarness | None = None
) -> Iterator[tuple[Machine, Served]]:
    harness = harness if harness is not None else FakeHarness()
    data = tmp_path / "data"
    data.mkdir()
    settings = {"codex.enabled": False, "copilot.enabled": False, "ona-place.enabled": False}
    if place == "ssh":
        fixture = tmp_path / "ssh"
        fixture.mkdir()
        with computer(fixture, monkeypatch) as remote:
            stand_in(remote.home, remote.bin)
            hosts = [{"id": "test", "name": "SSH test", "host": ALIAS, "folder": str(remote.home)}]
            (data / "settings.json").write_text(
                json.dumps({"shared": settings | {SETTING: json.dumps(hosts)}})
            )
            with served(data, free_port(), harness) as kernel:
                yield Machine("ssh-test", remote.home, remote.tmux), kernel
        return

    home, programs = tmp_path / "agent-home", tmp_path / "bin"
    home.mkdir()
    programs.mkdir()
    stand_in(home, programs)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    socket = socket_of(data)
    (data / "settings.json").write_text(json.dumps({"shared": settings}))

    def tmux(*args: str) -> str:
        return local_tmux(socket, *args)

    try:
        with served(data, free_port(), harness) as kernel:
            yield Machine("local", home, tmux), kernel
    finally:
        with suppress(subprocess.CalledProcessError, ProcessLookupError):
            if pid := tmux("display-message", "-p", "#{pid}"):
                os.kill(int(pid), signal.SIGTERM)


@pytest.fixture(params=["local", "ssh"])
def configured(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Machine, Served]]:
    with running_machine(request.param, tmp_path, monkeypatch) as configured:
        yield configured


def terminal_lifecycle(frame: str | bytes) -> bool:
    message = json.loads(frame)
    if message.get("method") != "kernel.terminals.output":
        return False
    return bool(message["params"]["screen"] or message["params"]["ended"])


def terminal_change(frame: dict[str, Any]) -> bool:
    return (
        frame.get("method") == "kernel.event"
        and frame["params"]["topic"] == "kernel.terminals.changed"
    )


def open_detach_view(browser: Browser, address: str) -> tuple[Opened, WebSocket]:
    context = browser.new_context(viewport={"width": 1200, "height": 700})
    sockets: list[WebSocket] = []

    def remember(socket: WebSocket) -> None:
        sockets.append(socket)

    context.on("page", lambda page: page.on("websocket", remember))
    opened = Opened(context, address)
    opened.row("Detach").locator(".row-main").click()
    view_button(opened.page, "Chat and terminal").click()
    (websocket,) = sockets
    return opened, websocket


def wait_for_dead_pane(machine: Machine, target: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if machine.tmux("display-message", "-p", "-t", f"{target}:", "#{pane_dead}") == "1":
            return
        time.sleep(0.02)
    raise AssertionError(f"{target} still has a live pane")


def test_detaching_tmux_clients_keeps_the_terminal_view_and_input(
    browser: Browser, configured: tuple[Machine, Served]
) -> None:
    machine, kernel = configured
    session = kernel.call(
        "kernel.sessions.create",
        {
            "harness": "claude-code",
            "place": machine.place,
            "folder": str(machine.home),
            "name": "Detach",
        },
    )
    id, name = session["id"], session["terminal"]
    target = f"={name}"
    ref = {"place": machine.place, "name": name}
    opened, websocket = open_detach_view(browser, kernel.address)
    page = opened.page
    screen = expect(page.locator("#terminal .xterm-rows"))
    screen.to_contain_text(">")
    kernel.call("kernel.sessions.send", {"id": id, "text": "old screen"})
    screen.to_contain_text("Echo: old screen")
    kernel.call("kernel.terminals.send", ref | {"data": ""})

    received: list[dict[str, Any]] = []
    websocket.on("framereceived", lambda frame: received.append(json.loads(frame)))
    pane = machine.tmux("display-message", "-p", "-t", f"{target}:", "#{pane_pid}")
    assert pane.isdigit()
    clients = machine.tmux("list-clients", "-t", target, "-F", "#{client_pid}").splitlines()
    assert len(clients) == 1
    with websocket.expect_event("framereceived", terminal_lifecycle, timeout=8000) as recovery:
        machine.tmux("detach-client", "-s", target)
    output = json.loads(recovery.value)["params"]
    assert machine.tmux("display-message", "-p", "-t", f"{target}:", "#{pane_pid}") == pane
    assert set(clients).isdisjoint(
        machine.tmux("list-clients", "-t", target, "-F", "#{client_pid}").splitlines()
    )
    assert (output["screen"], output["ended"]) == (True, False)
    assert b"Echo: old screen" in base64.b64decode(output["data"])
    expect(page.get_by_role("textbox", name="Terminal input")).to_be_editable()
    page.locator("#terminal .xterm").click()
    page.keyboard.type("typed after detach")
    page.keyboard.press("Enter")
    screen.to_contain_text("Echo: typed after detach")
    expect(page.locator("#chat .msg.agent")).to_contain_text(
        ["Echo: old screen", "Echo: typed after detach"]
    )

    with websocket.expect_event("framereceived", lambda frame: terminal_change(json.loads(frame))):
        page.keyboard.type("/exit")
        page.keyboard.press("Enter")
        wait_for_dead_pane(machine, target)
        terminals = kernel.call("kernel.terminals.list")["terminals"]
        (ended,) = [terminal for terminal in terminals if terminal["name"] == name]
        assert not ended["alive"]
    expect(page.locator(".terminal-notice")).to_have_text("This terminal has ended.")
    changes = [frame["params"]["payload"] for frame in received if terminal_change(frame)]
    assert changes == [ref | {"change": "ended"}]
    opened.close()


@pytest.mark.parametrize("place", ["local", "ssh"])
def test_a_retained_terminal_reports_when_its_shell_exits(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    with running_machine(place, tmp_path, monkeypatch, shell()) as (machine, kernel):
        session = kernel.call(
            "kernel.sessions.create",
            {
                "harness": "shell",
                "place": machine.place,
                "folder": str(machine.home),
                "name": "Detach",
            },
        )
        name = session["terminal"]
        ref = {"place": machine.place, "name": name}
        opened, websocket = open_detach_view(browser, kernel.address)
        page = opened.page
        screen = expect(page.locator("#terminal .xterm-rows"))
        page.locator("#terminal .xterm").click()
        page.keyboard.type("echo ready-$((2+2))")
        page.keyboard.press("Enter")
        screen.to_contain_text("ready-4")
        assert machine.tmux("list-clients", "-t", f"={name}", "-F", "#{client_pid}")

        changes: list[dict[str, Any]] = []

        def changed(frame: str | bytes) -> None:
            message = json.loads(frame)
            if terminal_change(message):
                changes.append(message["params"]["payload"])

        websocket.on("framereceived", changed)
        page.keyboard.type("exit 0")
        page.keyboard.press("Enter")
        wait_for_dead_pane(machine, f"={name}")
        rows = kernel.call("kernel.terminals.list")["terminals"]
        (terminal,) = [row for row in rows if row["name"] == name]
        assert not terminal["alive"]
        expect(page.locator(".terminal-notice")).to_have_text("This terminal has ended.")
        screen.to_contain_text("ready-4")
        assert changes == [ref | {"change": "ended"}]
        opened.close()


def receive_output(websocket: ClientConnection) -> dict[str, Any]:
    message = json.loads(websocket.recv(timeout=8))
    if "id" in message:
        assert "result" in message, message
        message = json.loads(websocket.recv(timeout=8))
    assert message["method"] == "kernel.terminals.output"
    return dict(message["params"])


def test_ssh_exit_recovers_the_last_line_without_resetting_scrollback(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = b"final-59"
    original = Control.readline
    skipped = Event()

    async def skip_final_output(control: Control) -> bytes:
        while True:
            line = await original(control)
            if not line.startswith(b"%output ") or marker not in line:
                return line
            skipped.set()

    monkeypatch.setattr(Control, "readline", skip_final_output)
    with running_machine("ssh", tmp_path, monkeypatch, shell()) as (machine, kernel):
        session = kernel.call(
            "kernel.sessions.create",
            {
                "harness": "shell",
                "place": machine.place,
                "folder": str(machine.home),
                "name": "Detach",
            },
        )
        name = session["terminal"]
        target = f"={name}"
        opened, websocket = open_detach_view(browser, kernel.address)
        page = opened.page
        terminal = page.locator("#terminal .xterm")
        screen = expect(page.locator("#terminal .xterm-rows"))
        terminal.click()
        page.keyboard.type("echo history-$((20+22)); seq 100 $((10*20))")
        page.keyboard.press("Enter")
        screen.to_contain_text("200")

        received: list[dict[str, Any]] = []
        websocket.on("framereceived", lambda frame: received.append(json.loads(frame)))
        page.keyboard.type("printf 'final-%s\\n' $((58+1))")
        page.keyboard.press("Enter")
        assert skipped.wait(5)
        assert marker.decode() in machine.tmux("capture-pane", "-p", "-t", f"{target}:")
        with websocket.expect_event("framereceived", terminal_lifecycle, timeout=8000):
            page.keyboard.type("exit 0")
            page.keyboard.press("Enter")
            wait_for_dead_pane(machine, target)
        assert marker.decode() in machine.tmux("capture-pane", "-p", "-t", f"{target}:")
        expect(page.locator(".terminal-notice")).to_have_text("This terminal has ended.")
        screen.to_contain_text(marker.decode())
        outputs = [
            frame["params"]
            for frame in received
            if frame.get("method") == "kernel.terminals.output"
        ]
        assert sum(output["ended"] for output in outputs) == 1
        assert outputs[-1]["ended"]
        assert all(not output["screen"] for output in outputs)
        assert marker in b"".join(base64.b64decode(output["data"]) for output in outputs[:-1])
        assert sum(terminal_change(frame) for frame in received) == 1
        terminal.hover()
        scrollbar = terminal.locator(".scrollbar.vertical")
        scrollbar.locator(".slider").drag_to(scrollbar, target_position={"x": 7, "y": 1})
        screen.to_contain_text("history-42")
        opened.close()


@pytest.mark.parametrize("configured", ["ssh"], indirect=True)
def test_an_ssh_watch_gets_a_replacement_screen_when_the_connection_returns(
    configured: tuple[Machine, Served],
) -> None:
    machine, kernel = configured
    ref = {"place": machine.place, "name": "retained"}
    kernel.call("kernel.terminals.start", ref | {"command": ["cat"], "folder": str(machine.home)})

    async def break_connection() -> None:
        assert kernel.kernel is not None
        place = kernel.kernel.contributions.of(PLACES)[machine.place].implementation
        assert isinstance(place, SshPlace)
        assert place.transport is not None
        place.transport.process.kill()

    address = f"ws://127.0.0.1:{kernel.port}/api/v1/ws"
    try:
        with connect(address) as websocket:
            websocket.send(
                json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "method": "kernel.terminals.watch", "params": ref}
                )
            )
            assert receive_output(websocket)["screen"]
            text = base64.b64encode(b"retained").decode()
            kernel.call("kernel.terminals.send", ref | {"data": text})
            assert base64.b64decode(receive_output(websocket)["data"]) == b"retained"
            kernel.run(break_connection)
            output = receive_output(websocket)
            assert (output["screen"], output["ended"]) == (True, False)
            assert b"retained" in base64.b64decode(output["data"])
    finally:
        kernel.call("kernel.terminals.end", ref)

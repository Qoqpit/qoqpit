"""Two open pages watch a synthetic Copilot across a real local tmux relaunch."""

import json
from collections.abc import Iterator
from contextlib import ExitStack
from functools import partial
from pathlib import Path

import pytest
from playwright.sync_api import Browser, WebSocket, expect

from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.testing.fake_harness import FakeHarness
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.places import own_tmux

NAME = "Resume this session"


@pytest.fixture
def copilot_kernel(tmp_path: Path) -> Iterator[Served]:
    data = tmp_path / "data"
    data.mkdir()
    settings = {
        f"{plugin.parent.name}.enabled": False
        for plugin in BUILT_IN.glob("*/plugin.toml")
        if plugin.parent.name not in {"basic-agents", "copilot", "local-place"}
    }
    (data / "settings.json").write_text(json.dumps({"shared": settings}))
    with own_tmux(data), served(data, free_port(), FakeHarness()) as kernel:
        yield kernel


def open_page(browser: Browser, address: str) -> tuple[Opened, WebSocket, list[dict[str, str]]]:
    context = browser.new_context(viewport={"width": 1200, "height": 700})
    changes: list[dict[str, str]] = []
    sockets: list[WebSocket] = []

    def receive(frame: str | bytes) -> None:
        message = json.loads(frame)
        if (
            message.get("method") == "kernel.event"
            and message["params"]["topic"] == "kernel.terminals.changed"
        ):
            changes.append(message["params"]["payload"])

    def observe(socket: WebSocket) -> None:
        sockets.append(socket)
        socket.on("framereceived", receive)

    context.on("page", lambda page: page.on("websocket", observe))
    opened = Opened(context, address)
    (socket,) = sockets
    return opened, socket, changes


def terminal_output(frame: str | bytes, flag: str) -> bool:
    message = json.loads(frame)
    return message.get("method") == "kernel.terminals.output" and bool(message["params"][flag])


@pytest.mark.usefixtures("copilot_cli")
def test_two_open_terminal_views_follow_the_same_session_after_resume(
    browser: Browser, copilot_kernel: Served, tmp_path: Path
) -> None:
    with ExitStack() as stack:
        open_views = [open_page(browser, copilot_kernel.address) for _ in range(2)]
        for opened, _, _ in open_views:
            stack.callback(opened.close)

        started = copilot_kernel.call(
            "kernel.sessions.create",
            {"place": "local", "folder": str(tmp_path), "harness": "copilot", "name": NAME},
        )
        for opened, _, _ in open_views:
            opened.row(NAME).locator(".row-main").click()
            view_button(opened.page, "Chat and terminal").click()
            expect(opened.page.locator("#terminal .xterm-rows")).to_contain_text("Interactive")

        first = open_views[0][0].page
        first.locator("#terminal .xterm").click()
        with ExitStack() as endings:
            for _, socket, _ in open_views:
                endings.enter_context(
                    socket.expect_event(
                        "framereceived", partial(terminal_output, flag="ended"), timeout=8000
                    )
                )
            first.keyboard.press("Control+d")
        for opened, _, _ in open_views:
            expect(opened.row(NAME)).to_contain_text("Interrupted")
            expect(opened.page.locator(".terminal-notice")).to_have_text("This terminal has ended.")

        with ExitStack() as screens:
            for _, socket, _ in open_views:
                screens.enter_context(
                    socket.expect_event(
                        "framereceived", partial(terminal_output, flag="screen"), timeout=8000
                    )
                )
            resumed = copilot_kernel.call("kernel.sessions.resume", {"id": started["id"]})
        for key in ("id", "conversation", "terminal"):
            assert resumed[key] == started[key]

        for number, (opened, _, changes) in enumerate(open_views):
            page = opened.page
            expect(view_button(page, "Chat and terminal")).to_have_attribute("aria-pressed", "true")
            expect(page.locator(".terminal-notice")).to_be_hidden()
            expect(page.locator("#terminal .xterm-rows")).to_contain_text("Interactive")
            page.locator("#terminal .xterm").click()
            text = f"typed through terminal {number + 1}"
            page.keyboard.type(text)
            page.keyboard.press("Enter")
            for other, _, _ in open_views:
                expect(other.page.locator("#chat .msg.agent .msg-body").last).to_have_text(
                    f"Echo: {text}"
                )
            terminal_changes = [
                change["change"] for change in changes if change["name"] == started["terminal"]
            ]
            assert terminal_changes == ["started", "ended", "started"]

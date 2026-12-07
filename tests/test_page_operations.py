"""The normal forms retry an accepted operation over a fresh WebSocket."""

import json
import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, WebSocketRoute, expect

from qoqpit.kernel.harnesses import Delivery, Usage
from qoqpit.kernel.input_confirmation import FileBoundary, WaitingInput
from qoqpit.kernel.places import InputUncertainError
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says
from tests.kernel import free_port
from tests.page import Opened, served
from tests.places import own_tmux

START = "kernel.sessions.create"
SEND = "kernel.sessions.send"
TEXT = "Check the synthetic draft"


def test_start_waits_for_places_on_a_cold_page(browser: Browser, tmp_path: Path) -> None:
    held: list[tuple[WebSocketRoute, str | bytes]] = []
    release = False

    def route(socket: WebSocketRoute) -> None:
        kernel = socket.connect_to_server()
        reading: set[int] = set()

        def request(message: str | bytes) -> None:
            call = json.loads(message)
            if call["method"] == "kernel.terminals.list":
                reading.add(call["id"])
            kernel.send(message)

        def reply(message: str | bytes) -> None:
            if not release and json.loads(message).get("id") in reading:
                held.append((socket, message))
            else:
                socket.send(message)

        socket.on_message(request)
        kernel.on_message(reply)

    with served(tmp_path / "data", free_port(), FakeHarness()) as kernel:
        context = browser.new_context()
        context.route_web_socket("**/api/v1/ws", route)
        opened = Opened(context, kernel.address)
        try:
            opened.page.locator("#new-session").click()
            dialog = opened.page.get_by_role("dialog", name="New session")
            start = dialog.get_by_role("button", name="Start", exact=True)
            expect(dialog.get_by_label("Place")).to_have_value("")
            expect(start).to_be_disabled()
            dialog.get_by_role("textbox", name="Folder").fill(str(tmp_path))
            dialog.get_by_label("Harness").select_option("fake")
            dialog.get_by_role("checkbox", name="Run in PRoot").check()
            expect(dialog.get_by_label("Place")).to_have_attribute("aria-busy", "true")
            release = True
            for socket, answer in held:
                socket.send(answer)
            expect(start).to_be_enabled()
            start.click()
            expect(dialog.get_by_role("alert")).to_contain_text("cannot use PRoot")
        finally:
            opened.close()


@dataclass
class LostReplies:
    requests: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: {START: [], SEND: []})
    lost: set[str] = field(default_factory=set)

    def route(self, socket: WebSocketRoute) -> None:
        kernel = socket.connect_to_server()
        awaiting: dict[int, str] = {}

        def request(message: str | bytes) -> None:
            call = json.loads(message)
            if (method := call["method"]) in self.requests:
                awaiting[call["id"]] = method
                self.requests[method].append(call["params"])
            kernel.send(message)

        def reply(message: str | bytes) -> None:
            answer = json.loads(message)
            method = awaiting.pop(answer.get("id"), None)
            if method is not None and method not in self.lost and "result" in answer:
                self.lost.add(method)
                socket.close()
            else:
                socket.send(message)

        socket.on_message(request)
        kernel.on_message(reply)


def test_the_page_retries_a_start_and_send_then_allows_a_deliberate_repeat(
    browser: Browser, tmp_path: Path
) -> None:
    harness = FakeHarness(
        answer=lambda text: [Says(f"Echo: {text}", Usage("reply", "fake-small")), Finishes()]
    )
    losses = LostReplies()
    with served(tmp_path / "data", free_port(), harness) as kernel:
        context = browser.new_context()
        context.route_web_socket("**/api/v1/ws", losses.route)
        opened = Opened(context, kernel.address)
        try:
            page = opened.page
            page.click("#new-session")
            form = page.locator("#create-dialog")
            form.locator("select[name=harness]").select_option("fake")
            form.locator("select[name=place]").select_option("fake")
            expect(form.locator("select[name=model]")).to_have_value('{"source":"own"}')
            form.locator("input[name=folder]").fill(str(tmp_path))
            form.locator("input[name=name]").fill("Retry fixture")
            form.get_by_role("button", name="Start", exact=True).click()
            expect(form.get_by_role("button", name="Retry start")).to_be_visible()
            (original,) = kernel.call("kernel.sessions.list")["sessions"]

            page.reload()
            expect(page.locator("body")).to_have_attribute("data-connection", "connected")
            page.click("#new-session")
            form.get_by_role("button", name="Retry start").click()
            expect(form).to_be_hidden()
            expect(page.locator("#title")).to_have_text("Retry fixture")
            assert [row["id"] for row in kernel.call("kernel.sessions.list")["sessions"]] == [
                original["id"]
            ]

            draft = page.get_by_role("textbox", name="Message")
            draft.fill(TEXT)
            draft.press("Enter")
            retry = page.get_by_role("button", name="Retry send")
            expect(retry).to_be_visible()
            draft.fill("A different draft")
            expect(page.locator("body")).to_have_attribute("data-connection", "connected")
            retry.click()
            expect(retry).to_be_hidden()
            expect(draft).to_have_value("A different draft")
            answers = page.locator(".msg.agent", has_text=f"Echo: {TEXT}")
            expect(answers).to_have_count(1)

            draft.fill(TEXT)
            draft.press("Enter")
            expect(answers).to_have_count(2)
        finally:
            opened.close()

    start, retried_start = losses.requests[START]
    send, retried_send, deliberate_send = losses.requests[SEND]
    assert start == retried_start
    assert start["operationKey"]
    assert send == retried_send
    assert deliberate_send["operationKey"] != send["operationKey"]
    assert harness.session(original["id"]).received == [TEXT, TEXT]


@pytest.fixture
def trusted_claude_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (home / ".claude.json").write_text(
        json.dumps({"projects": {str(work): {"hasTrustDialogAccepted": True}}})
    )
    command = shlex.join(
        (sys.executable, "-I", str(Path(__file__).with_name("claude_stand_in.py")))
    )
    claude = home / "claude"
    claude.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
    claude.chmod(0o700)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{home}{os.pathsep}{os.environ['PATH']}")
    return work


def previous_start(data: Path) -> str:
    id = "historical-fixture"
    moment = "2026-01-01T10:00:00Z"
    record = {
        "id": id,
        "name": "Earlier attempt",
        "harness": "claude-code",
        "place": "local",
        "folder": str(data.parent / "historically-missing"),
        "created": moment,
        "active": moment,
        "startOperation": {"key": "earlier-start", "intent": "earlier-intent", "finished": False},
    }
    data.mkdir()
    (data / "sessions.json").write_text(json.dumps({"sessions": [record]}))
    return id


def test_the_form_explains_a_missing_folder_and_can_retry_the_corrected_start(
    browser: Browser, tmp_path: Path, trusted_claude_folder: Path
) -> None:
    data = tmp_path / "data"
    earlier = previous_start(data)
    losses = LostReplies()

    with own_tmux(data), served(data, free_port(), FakeHarness()) as kernel:
        context = browser.new_context()
        context.route_web_socket("**/api/v1/ws", losses.route)
        opened = Opened(context, kernel.address)
        try:
            expect(opened.row("Earlier attempt").locator(".harness")).to_have_text("Claude Code")
            opened.page.locator("#new-session").click()
            dialog = opened.page.get_by_role("dialog", name="New session")
            dialog.get_by_label("Harness").select_option("claude-code")
            dialog.get_by_label("Place").select_option(label="This computer")
            dialog.get_by_label("Work in").select_option(label="This folder")
            folder = dialog.get_by_role("textbox", name="Folder")
            missing = str(tmp_path / "from-a-different-computer")
            folder.fill(missing)
            dialog.get_by_label("Name").fill("Corrected folder fixture")
            start = dialog.get_by_role("button", name="Start", exact=True)
            start.click()

            alert = dialog.get_by_role("alert")
            expect(alert).to_contain_text(f"no directory at {missing!r} on This computer")
            expect(folder).to_have_accessible_description(
                "Enter a path on the selected computer. “This computer” is where Qoqpit runs."
            )
            expect(folder).to_be_editable()
            expect(folder).to_have_value(missing)
            assert [row["id"] for row in kernel.call("kernel.sessions.list")["sessions"]] == [
                earlier
            ]
            assert kernel.call("kernel.terminals.list")["terminals"] == []

            folder.fill(str(trusted_claude_folder))
            start.click()
            retry = dialog.get_by_role("button", name="Retry start")
            expect(retry).to_be_visible(timeout=10_000)
            _, accepted = kernel.call("kernel.sessions.list")["sessions"]
            expect(opened.page.locator("body")).to_have_attribute("data-connection", "connected")
            retry.click()
            expect(dialog).to_be_hidden()
            expect(opened.page.locator("#title")).to_have_text("Corrected folder fixture")
            assert [row["id"] for row in kernel.call("kernel.sessions.list")["sessions"]] == [
                earlier,
                accepted["id"],
            ]
            assert [row["name"] for row in kernel.call("kernel.terminals.list")["terminals"]] == [
                accepted["terminal"]
            ]
        finally:
            opened.close()

    refused, started, retried = losses.requests[START]
    assert refused["operationKey"] != started["operationKey"]
    assert started == retried


@dataclass
class HeldSendReply:
    requests: list[dict[str, Any]] = field(default_factory=list)
    held: tuple[WebSocketRoute, str | bytes] | None = None

    def route(self, socket: WebSocketRoute) -> None:
        kernel = socket.connect_to_server()
        held_id = None
        uncertain_event = None

        def request(message: str | bytes) -> None:
            nonlocal held_id
            call = json.loads(message)
            if call["method"] == SEND:
                if not self.requests:
                    held_id = call["id"]
                self.requests.append(call["params"])
            kernel.send(message)

        def reply(message: str | bytes) -> None:
            nonlocal uncertain_event
            answer = json.loads(message)
            params = answer.get("params", {})
            if held_id is not None and answer.get("id") == held_id:
                assert answer["error"]["code"] == -32005
                self.held = (socket, message)
                if uncertain_event is not None:
                    socket.send(uncertain_event)
            elif (
                held_id is not None
                and self.held is None
                and params.get("topic") == "kernel.sessions.chat.changed"
                and params["payload"]["event"].get("uncertain")
            ):
                uncertain_event = message
            else:
                socket.send(message)

        socket.on_message(request)
        kernel.on_message(reply)

    def release(self, *, lost: bool) -> None:
        assert self.held is not None
        socket, message = self.held
        if lost:
            socket.close()
        else:
            socket.send(message)

    def check_requests(self, id: str, first: str, second: str, *, lost: bool) -> None:
        texts = [first, first, second] if lost else [first, second]
        assert [request["id"] for request in self.requests] == [id] * len(texts)
        assert [request["text"] for request in self.requests] == texts
        initial, followup = self.requests[0], self.requests[-1]
        assert initial["operationKey"]
        assert followup["operationKey"]
        assert initial["operationKey"] != followup["operationKey"]
        if lost:
            assert self.requests[1] == initial


@pytest.mark.parametrize(("control", "lost"), [("Enter", False), ("Send", False), ("Send", True)])
def test_sending_again_before_a_reply_keeps_both_messages_in_order(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, control: str, *, lost: bool
) -> None:
    harness = FakeHarness()
    wire = HeldSendReply()
    first, second, draft = "Check the transcript", "Keep this one", "A later draft"

    async def hold(message: WaitingInput) -> Delivery:
        if message.text == first:
            assert await message.begin_paste(FileBoundary("/fake/log", size=15))
            await message.unconfirmed()
            raise InputUncertainError("tmux did not confirm the Enter")
        return "queued"

    with served(tmp_path / "data", free_port(), harness) as kernel:
        id = kernel.call(
            START, {"harness": "fake", "place": "fake", "folder": "/work", "name": "Receiver"}
        )["id"]
        monkeypatch.setattr(harness.session(id), "try_input", hold)
        context = browser.new_context()
        context.route_web_socket("**/api/v1/ws", wire.route)
        opened = Opened(context, kernel.address)
        try:
            page = opened.page
            opened.row("Receiver").locator(".row-main").click()
            box = page.get_by_role("textbox", name="Message")
            box.fill(first)
            box.press("Enter")
            expect(page.locator(".msg.waiting .msg-mark")).to_have_text("Receipt uncertain")
            assert wire.held is not None

            box.fill(second)
            if control == "Enter":
                box.press("Enter")
            else:
                send = page.get_by_role("button", name="Send", exact=True)
                expect(send).to_be_enabled()
                send.click()
            expect(box).to_have_value("")
            box.fill(draft)
            wire.release(lost=lost)
            if lost:
                retry = page.get_by_role("button", name="Retry send")
                expect(retry).to_be_visible()
                page.reload()
                expect(page.locator("body")).to_have_attribute("data-connection", "connected")
                retry.click()

            expect(page.locator(".msg.person.waiting .msg-body")).to_have_text([first, second])
            expect(page.locator(".msg.waiting .msg-mark").first).to_have_text("Receipt uncertain")
            expect(box).to_have_value(draft)
            waiting = kernel.call("kernel.sessions.chat", {"id": id})["waiting"]
            assert [(row["text"], row["uncertain"]) for row in waiting] == [
                (first, True),
                (second, False),
            ]
        finally:
            opened.close()

    wire.check_requests(id, first, second, lost=lost)

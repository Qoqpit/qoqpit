"""The new-session form can open before the kernel has listed its harnesses."""

import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, WebSocketRoute, expect

from qoqpit.testing.fake_harness import CAPABILITIES, FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served, unfold_advanced


class HarnessList:
    def __init__(self, *, untrusting: bool = False) -> None:
        self.held: list[tuple[WebSocketRoute, str | bytes]] = []
        self.starts: list[dict[str, Any]] = []
        self.released = False
        self.untrusting = untrusting
        """Add a harness whose Start does not trust the folder, as none of the built-in ones."""

    def route(self, socket: WebSocketRoute) -> None:
        server = socket.connect_to_server()
        reading: set[int] = set()

        def request(message: str | bytes) -> None:
            call = json.loads(message)
            if call["method"] == "kernel.harnesses.list":
                reading.add(call["id"])
            elif call["method"] == "kernel.sessions.create":
                self.starts.append(call["params"])
            server.send(message)

        def reply(message: str | bytes) -> None:
            answer = json.loads(message)
            if self.untrusting and answer.get("id") in reading:
                message = json.dumps(untrusting(answer))
            if not self.released and answer.get("id") in reading:
                self.held.append((socket, message))
            else:
                socket.send(message)

        socket.on_message(request)
        server.on_message(reply)

    def release(self) -> None:
        self.released = True
        for socket, message in self.held:
            socket.send(message)
        self.held.clear()


def untrusting(answer: dict[str, Any]) -> dict[str, Any]:
    harnesses = answer["result"]["harnesses"]
    fake = next(harness for harness in harnesses if harness["id"] == "fake")
    capabilities = {**fake["capabilities"], "workspaceTrustOnStart": False}
    harnesses.append({**fake, "id": "plain", "name": "Plain", "capabilities": capabilities})
    return answer


@pytest.fixture
def delayed_harnesses(
    browser: Browser, tmp_path: Path
) -> Iterator[tuple[Opened, Served, HarnessList]]:
    wire = HarnessList()
    with served(tmp_path / "data", free_port(), FakeHarness()) as kernel:
        context = browser.new_context()
        context.route_web_socket("**/api/v1/ws", wire.route)
        opened = Opened(context, kernel.address)
        try:
            yield opened, kernel, wire
        finally:
            opened.close()


@pytest.mark.parametrize("reopen", [False, True], ids=["open", "reopened"])
def test_harnesses_arriving_late_update_the_open_form(
    delayed_harnesses: tuple[Opened, Served, HarnessList], tmp_path: Path, *, reopen: bool
) -> None:
    opened, kernel, wire = delayed_harnesses
    page = opened.page
    new = page.locator("#new-session")
    new.click()
    dialog = page.get_by_role("dialog", name="New session")
    harness = dialog.locator(".agent-cards").get_by_role("radio")
    place = dialog.get_by_label("Place")
    model = dialog.get_by_label("Model")
    start = dialog.get_by_role("button", name="Start session", exact=True)
    expect(harness).to_be_disabled()
    expect(harness).to_have_accessible_name("Loading agents…")
    expect(dialog.locator(".agent-cards")).to_have_attribute("aria-busy", "true")
    if reopen:
        dialog.get_by_role("button", name="Cancel").click()
        new.click()
        expect(harness).to_be_disabled()

    folder = dialog.get_by_role("textbox", name="Folder")
    name = dialog.get_by_role("textbox", name="Name")
    workspace = dialog.get_by_label("Work in")
    folder.fill(str(tmp_path))
    name.fill("Delayed harness")
    place.select_option("fake")
    unfold_advanced(dialog)
    workspace.select_option("folder")
    expect(start).to_be_disabled()
    dialog.locator("form").evaluate("(form) => form.requestSubmit()")
    assert wire.starts == []
    expect(model.locator("option")).to_have_count(0)

    wire.release()
    expect(harness.first).to_be_enabled()
    expect(dialog.locator(".agent-cards")).not_to_have_attribute("aria-busy", "true")
    expect(dialog.locator('[name=harness][value="fake"]')).to_have_accessible_name("Fake")
    expect(dialog.locator('[name=harness][value="claude-code"]')).to_be_checked()
    expect(model.locator("option")).to_have_text(["Default model"])
    expect(place).to_have_value("fake")
    expect(folder).to_have_value(str(tmp_path))
    expect(name).to_have_value("Delayed harness")
    expect(workspace).to_have_value("folder")

    choose_agent(dialog, "fake")
    expect(model.locator("option")).to_have_text(["Default model", "Fake small", "Fake large"])
    choose_agent(dialog, "claude-code")
    expect(model.locator("option")).to_have_text(["Default model"])
    choose_agent(dialog, "fake")
    model.select_option(label="Fake large")
    expect(start).to_be_enabled()
    start.click()
    expect(dialog).to_be_hidden()
    [created] = kernel.call("kernel.sessions.list")["sessions"]
    assert (created["harness"], created["place"], created["model"]) == (
        "fake",
        "fake",
        "fake-large",
    )
    assert len(wire.starts) == 1


def test_start_explains_workspace_trust_and_sends_it_with_the_selected_scope(
    browser: Browser, tmp_path: Path
) -> None:
    harness = FakeHarness(capabilities=replace(CAPABILITIES, workspace_trust_on_start=True))
    wire = HarnessList(untrusting=True)
    wire.release()
    with served(tmp_path / "data", free_port(), harness) as kernel:
        context = browser.new_context()
        context.route_web_socket("**/api/v1/ws", wire.route)
        opened = Opened(context, kernel.address)
        try:
            page = opened.page
            page.locator("#new-session").click()
            form = page.get_by_role("dialog", name="New session")
            start = form.get_by_role("button", name="Start session", exact=True)
            scope = form.locator("#workspace-trust")
            choose_agent(form, "plain")
            expect(scope).to_be_hidden()
            expect(start).not_to_have_attribute("aria-describedby", "workspace-trust")
            choose_agent(form, "copilot")
            expect(scope).to_be_visible()
            expect(start).to_have_attribute("aria-describedby", "workspace-trust")
            choose_agent(form, "plain")
            expect(scope).to_be_hidden()
            choose_agent(form, "fake")
            expect(scope).to_contain_text("selected computer and account")
            expect(scope).to_contain_text("inside a repository, the whole repository")
            expect(scope).to_contain_text("trust the hooks it asks to review")
            expect(scope).to_be_visible()
            expect(start).to_have_attribute("aria-describedby", "workspace-trust")
            form.get_by_label("Place").select_option("fake")
            form.get_by_role("textbox", name="Folder").fill("chosen folder")
            start.click()
            expect(form).to_be_hidden()
            [request] = wire.starts
            assert request["trustWorkspace"] is True
            assert (request["harness"], request["place"], request["folder"]) == (
                "fake",
                "fake",
                "chosen folder",
            )
        finally:
            opened.close()

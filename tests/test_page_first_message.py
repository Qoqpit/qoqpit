"""The New session form's Kind of agent and First message in a browser against a kernel with
the fake harness: a kind that names its harness chooses that agent, the session starts in
the kind with the message given once and shown as the person's, a refused start keeps both,
a start whose reply was lost is retried with both, and the form fits a small window."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served, unfold_advanced
from tests.test_agent_kinds import write
from tests.test_page_operations import START, LostReplies
from tests.test_session_marks import marked_plugin

FIRST = "Prepare the release notes\nfor the sidebar update."
KIND = (
    "---\nname: Release writer\ndescription: Writes release notes\nharness: marked\n"
    "icon: write\n---\nWrite them.\n"
)


def echo() -> FakeHarness:
    return FakeHarness(
        answer=lambda text: [Says(f"Echo: {text}", Usage("reply", "fake-small")), Finishes()]
    )


def prepared(data: Path) -> Path:
    """The kernel's data with a kind of the person's own that names the Marked agent, a
    second fake harness given by a plugin."""
    data.mkdir()
    write(data, "release-writer.md", KIND)
    marked_plugin(data / "plugins", "marked", "mark.svg")
    return data


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(prepared(tmp_path / "data"), free_port(), echo()) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(), kernel.address)
    yield opened
    opened.close()


def new_session(page: Page) -> Locator:
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    expect(dialog.locator(".agent-cards")).not_to_have_attribute("aria-busy", "true")
    return dialog


def choose_kind(dialog: Locator, name: str) -> None:
    dialog.get_by_role("button", name="Kind of agent").click()
    dialog.get_by_role("menu", name="Kind of agent").get_by_role("menuitem", name=name).click()


def fill(dialog: Locator, folder: str) -> Locator:
    """Choose the fake agent, the writer's kind and a folder, type the first message and
    give back the field."""
    choose_agent(dialog, "fake")
    choose_kind(dialog, "Release writer")
    choose_agent(dialog, "fake")
    dialog.get_by_role("textbox", name="Folder").fill(folder)
    message = dialog.get_by_role("textbox", name="First message")
    message.fill(FIRST)
    return message


def test_a_kind_chooses_its_agent_and_the_session_starts_with_the_first_message_once(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    dialog = new_session(page)
    choose_agent(dialog, "fake")
    kind = dialog.get_by_role("button", name="Kind of agent")
    expect(kind).to_have_text("NoneThe agent with no kind's instructions")
    message = dialog.get_by_role("textbox", name="First message")
    expect(message).to_have_value("")
    expect(message).to_have_attribute("placeholder", "Sent to the agent once it is ready")

    choose_kind(dialog, "Release writer")
    expect(kind).to_have_text("Release writerWrites release notes")
    expect(dialog.get_by_role("radio", name="Marked agent")).to_be_checked()
    choose_agent(dialog, "fake")
    expect(dialog.get_by_role("radio", name="Fake")).to_be_checked()
    expect(kind).to_contain_text("Release writer")
    dialog.get_by_role("textbox", name="Folder").fill("/work/acme-shop")
    message.fill(FIRST)
    dialog.get_by_role("button", name="Start session", exact=True).click()
    expect(dialog).to_be_hidden()

    (created,) = kernel.call("kernel.sessions.list")["sessions"]
    assert (created["harness"], created["kind"]) == ("fake", "release-writer")
    chat = page.locator("#chat")
    expect(chat.locator(".msg.person .msg-body")).to_have_text([FIRST])
    expect(chat).to_contain_text(f"Echo: {FIRST}")
    assert kernel.harness.session(created["id"]).received == [FIRST]
    row = opened.row(created["name"])
    expect(row.locator(".kind")).to_have_text("Release writer")
    expect(row.locator(".session-mark")).to_have_attribute("data-icon", "write")
    expect(page.locator("#session-mark")).to_have_attribute("aria-label", "Release writer, Fake")

    dialog = new_session(page)
    expect(dialog.get_by_role("textbox", name="First message")).to_have_value("")


def test_a_refused_start_keeps_the_kind_and_the_message_and_starts_again_with_them(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    dialog = new_session(page)
    message = fill(dialog, "/work")
    unfold_advanced(dialog).get_by_role("checkbox", name="Run in PRoot").check()
    start = dialog.get_by_role("button", name="Start session", exact=True)
    start.click()

    alert = dialog.get_by_role("alert")
    expect(alert.locator(".error-head")).to_have_text("Could not start the session.")
    expect(alert).to_contain_text("cannot use PRoot")
    first = dialog.locator("form > *:not([hidden]):not(.close)").evaluate_all(
        "(all) => all.slice(0, 3).map((node) => node.className || node.tagName)"
    )
    assert first == ["H2", "lead", "error start-error"]
    expect(dialog.get_by_role("button", name="Kind of agent")).to_contain_text("Release writer")
    expect(message).to_have_value(FIRST)
    expect(message).to_be_editable()
    assert kernel.call("kernel.sessions.list")["sessions"] == []

    dialog.get_by_role("checkbox", name="Run in PRoot").uncheck()
    start.click()
    expect(dialog).to_be_hidden()
    (created,) = kernel.call("kernel.sessions.list")["sessions"]
    assert created["kind"] == "release-writer"
    expect(page.locator("#chat .msg.person .msg-body")).to_have_text([FIRST])
    assert kernel.harness.session(created["id"]).received == [FIRST]


def test_a_start_whose_reply_was_lost_is_retried_with_the_kind_and_the_message(
    browser: Browser, tmp_path: Path
) -> None:
    losses = LostReplies()
    with served(prepared(tmp_path / "data"), free_port(), echo()) as kernel:
        context = browser.new_context()
        context.route_web_socket("**/api/v1/ws", losses.route)
        opened = Opened(context, kernel.address)
        try:
            page = opened.page
            dialog = new_session(page)
            message = fill(dialog, str(tmp_path))
            dialog.get_by_role("button", name="Start session", exact=True).click()
            retry = dialog.get_by_role("button", name="Retry start")
            expect(retry).to_be_visible()
            expect(message).to_be_disabled()
            expect(dialog.get_by_role("button", name="Kind of agent")).to_be_disabled()
            expect(page.locator("body")).to_have_attribute("data-connection", "connected")
            retry.click()
            expect(dialog).to_be_hidden()
            (created,) = kernel.call("kernel.sessions.list")["sessions"]
            expect(page.locator("#chat .msg.person .msg-body")).to_have_text([FIRST])
            assert kernel.harness.session(created["id"]).received == [FIRST]
        finally:
            opened.close()

    started, retried = losses.requests[START]
    assert started == retried
    assert (started["kind"], started["message"]) == ("release-writer", FIRST)


def test_the_form_keeps_the_order_a_person_fills_it_and_start_in_sight(
    browser: Browser, kernel: Served
) -> None:
    """In the window the mockups draw, 1440 by 900, with three agents and a plain terminal to
    choose from, as a person has them, and a refused start's banner, the form fits without
    scrolling."""
    for plugin in ("marked", "copilot"):
        kernel.call("kernel.plugins.disable", {"id": plugin})
    opened = Opened(browser.new_context(viewport={"width": 1440, "height": 900}), kernel.address)
    try:
        dialog = new_session(opened.page)
        fill(dialog, "/work")
        order = dialog.locator("form > :is(.field, .field-row, details):visible").evaluate_all(
            """(all) => all.map((node) => {
                const named = (text) => (text.textContent.trim() ? 1 : 3);
                const walker = document.createTreeWalker(node, 4, { acceptNode: named });
                return walker.nextNode().textContent.trim();
            })"""
        )
        assert order == [
            "Agent",
            "Kind of agent",
            "Folder",
            "Model",
            "Place",
            "First message",
            "Advanced: permissions, auto-compact, worktree, PRoot",
        ]
        unfold_advanced(dialog).get_by_role("checkbox", name="Run in PRoot").check()
        dialog.get_by_role("button", name="Start session", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("cannot use PRoot")
        dialog.locator("details.advanced summary").click()
        fits = dialog.evaluate(
            """(dialog) => {
                const start = [...dialog.querySelectorAll('button')]
                    .find((button) => button.textContent === 'Start session');
                const parts = [...dialog.querySelector('form').children]
                    .filter((part) => part.offsetParent !== null)
                    .map((part) => [part.className || part.tagName, part.offsetHeight]);
                return { fits: [dialog.scrollHeight <= dialog.clientHeight + 1,
                    start.getBoundingClientRect().bottom <= innerHeight],
                    heights: [dialog.scrollHeight, dialog.clientHeight], parts };
            }"""
        )
        assert fits["fits"] == [True, True], json.dumps(fits)
    finally:
        opened.close()

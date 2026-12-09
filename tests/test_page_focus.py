"""Focus mode in the page against a kernel with the fake harness: the head's Focus button
showing the session alone on the browser's full screen with a toast saying how to leave,
left by the button, its key, Escape and leaving the full screen; a browser that refuses the
full screen on a telephone; and a reload back to the ordinary page with the sidebar's own
collapsed state kept."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import choose, create

NAME = "Fix the login redirect"
ENTER = "Focus mode: only this session, full screen (Alt+F or Alt+')"
LEAVE = "Exit focus mode (Alt+F, Alt+' or Esc)"
SAID = "Focus mode. Leave with Alt+F, Alt+' or Esc."
FOCUS = re.compile(r"(^|\s)focus-mode(\s|$)")
REFUSED = """Element.prototype.requestFullscreen = function () {
    window.refusedFullscreen = (window.refusedFullscreen ?? 0) + 1;
    return Promise.reject(new TypeError('Permissions check failed'));
};"""


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        create(serving, NAME)
        create(serving, "Write the notes")
        yield serving


def open_page(browser: Browser, kernel: Served, width: int = 1280, script: str = "") -> Opened:
    context = browser.new_context(locale="en-US", viewport={"width": width, "height": 800})
    context.add_init_script(script)
    return Opened(context, kernel.address)


def expect_focus(page: Page, *, on: bool) -> None:
    """Focus mode on or off, as the page and its head's button show it."""
    button = page.locator("#focus-mode")
    expect(button).to_have_attribute("aria-pressed", str(on).lower())
    expect(button).to_have_attribute("title", LEAVE if on else ENTER)
    if on:
        expect(page.locator("body")).to_have_class(FOCUS)
        expect(page.locator(".sidebar")).to_be_hidden()
    else:
        expect(page.locator("body")).not_to_have_class(FOCUS)


def settled(page: Page, *, on: bool) -> None:
    """Focus mode on or off, and the browser's full screen with it, before the next key: a
    key pressed while the browser changes its screen may never reach the page, which then
    needs the focus given again, as a person's click gives it."""
    expect_focus(page, on=on)
    page.wait_for_function("(on) => (document.fullscreenElement !== null) === on", arg=on)


def test_focus_mode_shows_the_session_alone_and_is_left_by_its_button_key_escape_and_the_screen(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, NAME)
    button = page.locator("#focus-mode")
    expect(button).to_be_visible()
    expect(button).to_have_attribute("aria-keyshortcuts", "Alt+F Alt+'")
    expect_focus(page, on=False)
    order = page.evaluate(
        "[...document.querySelector('.bar').children].filter((n) => n.matches('#open-files,"
        " #focus-mode, #session-menu')).map((n) => n.id)"
    )

    button.click()
    expect_focus(page, on=True)
    expect(page.locator("#toast")).to_have_text(SAID)
    expect(page.locator("#title")).to_have_text(NAME)
    expect(page.locator("#chat .chat-text")).to_be_visible()
    page.wait_for_function("() => document.fullscreenElement !== null")
    button.click()
    expect_focus(page, on=False)
    expect(page.locator(".sidebar")).to_be_visible()
    page.wait_for_function("() => document.fullscreenElement === null")

    for key, on, where in [
        ("Alt+Quote", True, ".chat-list"),
        ("Alt+Quote", False, ".chat-list"),
        ("Alt+KeyF", True, ".chat-list"),
        ("Alt+KeyF", False, ".chat-text"),
        ("Alt+Quote", True, ".chat-list"),
    ]:
        page.locator(f"#chat {where}").focus()
        page.keyboard.press(key)
        settled(page, on=on)
    expect(page.locator("#chat .chat-text")).to_have_value("")
    page.locator("#session-menu").click()
    expect(page.locator(".menu:not([hidden])")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(".menu:not([hidden])")).to_have_count(0)
    expect_focus(page, on=True)
    page.locator("#chat .chat-text").focus()
    page.keyboard.press("Escape")
    settled(page, on=False)

    button.click()
    expect_focus(page, on=True)
    page.wait_for_function("() => document.fullscreenElement !== null")
    page.evaluate("document.exitFullscreen()")
    expect_focus(page, on=False)
    expect(page.locator(".sidebar")).to_be_visible()

    page.keyboard.press("Alt+Slash")
    row = page.locator(".shortcut-row", has_text="Focus mode")
    expect(row.locator("kbd")).to_have_text(["Alt", "F", "Alt", "'"])
    expect(row).to_contain_text("The first key not in the terminal, where it is the agent's.")
    opened.close()

    assert order == ["open-files", "focus-mode", "session-menu"]
    assert opened.console == []


def test_a_browser_that_refuses_the_full_screen_still_shows_the_session_alone(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel, width=390, script=REFUSED)
    page = opened.page
    drawer = page.locator(".bar > .sidebar-toggle")
    drawer.click()
    choose(page, NAME)
    button = page.locator("#focus-mode")
    expect(button).to_be_visible()
    size = button.bounding_box()

    button.click()
    expect_focus(page, on=True)
    expect(drawer).to_be_hidden()
    expect(page.locator("#chat .chat-text")).to_be_visible()
    page.wait_for_function("() => window.refusedFullscreen === 1")
    expect(page.locator("#toast")).to_have_text(SAID)
    page.locator("#chat .chat-list").focus()
    page.keyboard.press("Escape")
    expect_focus(page, on=False)
    expect(drawer).to_be_visible()
    opened.close()

    assert size is not None
    assert min(size["width"], size["height"]) >= 40
    assert opened.console == []


def test_a_reload_shows_the_ordinary_page_and_keeps_the_sidebar_collapsed_as_it_was(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, NAME)
    page.keyboard.press("Alt+Backslash")
    toggle = page.locator(".bar > .sidebar-toggle")
    expect(toggle).to_have_attribute("aria-pressed", "true")

    page.locator("#focus-mode").click()
    expect_focus(page, on=True)
    expect(toggle).to_be_hidden()
    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    expect(page.locator("body")).not_to_have_class(FOCUS)
    expect(page.locator(".sidebar")).to_be_hidden()
    expect(toggle).to_have_attribute("aria-pressed", "true")
    collapsed = page.evaluate("localStorage.getItem('qoqpit.sidebarCollapsed')")

    toggle.click()
    choose(page, NAME)
    page.locator("#focus-mode").click()
    expect_focus(page, on=True)
    page.keyboard.press("Alt+Quote")
    expect_focus(page, on=False)
    expect(page.locator(".sidebar")).to_be_visible()
    opened.close()

    assert collapsed == "true"

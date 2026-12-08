"""Copy in the bar for selected text where the page has no clipboard API: the page opened
over plain HTTP under a name other than localhost, so not a secure context. A click or
Enter on Copy carries the exact text in the browser's copy event, says "Copied" and keeps
the selection; a copy the browser does not make is said as refused. The clipboard is
never read and no permission is granted."""

from collections.abc import Iterator
from typing import Literal

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_selection_page import (
    LAST,
    SELECTED,
    SPACED,
    WIDE,
    answer,
    arrived,
    bar,
    beside,
    choose,
    conversation,
    drag,
    select,
    spaced,
)

Scheme = Literal["light", "dark"]
NAME = "qoqpit-http.test"
# What each copy event carried, read by a listener after the page's own.
RECORD = """window.carried = [];
window.addEventListener('copy', (event) => {
    window.carried.push(event.clipboardData.getData('text/plain'));
});"""
NOT_MADE = "document.execCommand = () => false;"


@pytest.fixture
def named(browser: Browser) -> Iterator[Browser]:
    """A browser of its own that finds NAME on this computer."""
    launched = browser.browser_type.launch(args=[f"--host-resolver-rules=MAP {NAME} 127.0.0.1"])
    yield launched
    launched.close()


@pytest.fixture
def kernel() -> Iterator[Served]:
    port = free_port()
    with served(None, port, FakeHarness(), browser_origin=f"http://{NAME}:{port}") as serving:
        conversation(serving)
        yield serving


def page_over_http(
    named: Browser, kernel: Served, scheme: Scheme, init: str, last: str = LAST
) -> Opened:
    context = named.new_context(viewport=WIDE, color_scheme=scheme)
    context.add_init_script(init)
    opened = Opened(context, f"http://{NAME}:{kernel.port}/")
    page = opened.page
    assert page.evaluate("[isSecureContext, navigator.clipboard === undefined]") == [False, True]
    choose(page, "Fix the login flow")
    expect(answer(page)).to_contain_text("def login(form):")
    arrived(page, last)
    return opened


def carried(page: Page) -> list[str]:
    found: list[str] = page.evaluate("window.carried")
    return found


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_over_plain_http_copy_carries_the_exact_text_on_a_click_and_on_enter(
    named: Browser, kernel: Served, scheme: Scheme
) -> None:
    opened = page_over_http(named, kernel, scheme, RECORD)
    page = opened.page

    drag(page, answer(page), "login form sends", "password")
    copy = bar(page).get_by_role("button", name="Copy")
    expect(copy).to_be_visible()
    beside(page)
    copy.click()
    expect(bar(page).get_by_role("status")).to_have_text("Copied")
    assert carried(page) == ["login form sends the password"]
    assert page.evaluate(SELECTED) == "login form sends the password"
    expect(bar(page)).to_be_hidden()

    select(spaced(page), "first line", "second line  \n")
    page.locator("#chat .chat-list").focus()
    expect(copy).to_be_visible()
    page.keyboard.press("Tab")
    page.keyboard.press("End")
    expect(copy).to_be_focused()
    page.keyboard.press("Enter")
    expect(bar(page).get_by_role("status")).to_have_text("Copied")
    assert carried(page) == ["login form sends the password", SPACED]
    assert page.evaluate("getSelection().getRangeAt(0).toString()") == SPACED
    expect(page.locator("#chat .chat-list")).to_be_focused()
    assert opened.console == []
    opened.close()


def test_over_plain_http_a_copy_not_made_is_said_and_the_selection_stays(
    named: Browser, kernel: Served
) -> None:
    opened = page_over_http(named, kernel, "light", f"{RECORD}\n{NOT_MADE}")
    page = opened.page

    drag(page, answer(page), "login form", "password")
    bar(page).get_by_role("button", name="Copy").click()
    refusal = bar(page).get_by_role("status")
    expect(refusal).to_have_text(
        "The browser did not let the page copy. The text stays selected: copy it with Ctrl+C."
    )
    expect(refusal).to_have_class("chat-selection-status refused")
    assert page.evaluate(SELECTED) == "login form sends the password"
    assert carried(page) == []
    opened.close()

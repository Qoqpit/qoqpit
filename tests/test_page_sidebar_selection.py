"""The sidebar's frame and status beside the actions for text selected in the chat: the bar
of actions stays inside the chat and off the selection when the sidebar is collapsed or
brought back; in a narrow window the sidebar opened over the chat takes the bar away and
nothing of it lies over the sidebar; a selection in the sidebar's indicators shows no bar;
and a selection in the chat does not turn Update off, while a written message does."""

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel import status_methods
from tests.page import Served
from tests.test_chat_selection_page import (
    NARROW,
    Scheme,
    answer,
    bar,
    beside,
    conversation,
    drag,
    kernel,
    page_for,
    select,
)

__all__ = ["kernel"]
# Wait for the next frame to be drawn. The chat moves as soon as the sidebar does, and the
# bar follows when the chat's size is observed, in that frame's drawing before it is shown;
# a reading in between finds the chat moved and the bar where it was.
DRAWN = "() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_bar_stays_beside_the_selection_as_the_sidebar_collapses_and_comes_back(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    conversation(kernel)
    opened = page_for(browser, kernel, scheme)
    page = opened.page
    drag(page, answer(page), "login form", "twice")
    expect(bar(page)).to_be_visible()
    before = beside(page)

    page.keyboard.press("Alt+Backslash")
    expect(page.locator(".sidebar")).to_be_hidden()
    expect(bar(page)).to_be_visible()
    page.evaluate(DRAWN)
    collapsed = beside(page)
    assert collapsed["chat"][0] == 9  # the card's gutter of 8 pixels and its edge
    assert collapsed["bar"][0] < before["bar"][0]
    page.keyboard.press("Alt+Backslash")
    expect(page.locator(".sidebar")).to_be_visible()
    expect(bar(page)).to_be_visible()
    page.evaluate(DRAWN)
    restored = beside(page)
    assert (restored["chat"], restored["bar"]) == (before["chat"], before["bar"])
    assert opened.console == []
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_in_a_narrow_window_the_sidebar_over_the_chat_takes_the_bar_away(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    conversation(kernel)
    opened = page_for(browser, kernel, scheme, NARROW)
    page = opened.page
    expect(page.locator(".sidebar")).to_be_hidden()
    width = page.locator(".main").evaluate("(node) => node.getBoundingClientRect().width")
    assert width == NARROW["width"]
    drag(page, answer(page), "Here is the fix", "fix")
    expect(bar(page)).to_be_visible()

    page.get_by_role("button", name="Show the sidebar").click()
    expect(page.locator(".sidebar")).to_be_visible()
    expect(bar(page)).to_be_hidden()
    page.locator("#indicators").evaluate(
        "(node) => getSelection().selectAllChildren(node.querySelector('.indicator-label'))"
    )
    page.wait_for_timeout(300)
    expect(bar(page)).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator(".sidebar")).to_be_hidden()
    opened.close()


def test_a_selection_in_the_chat_leaves_update_on_and_a_written_message_turns_it_off(
    browser: Browser, kernel: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    version = {"now": "first"}
    monkeypatch.setattr(status_methods, "page_version", lambda _folder: version["now"])
    conversation(kernel)
    opened = page_for(browser, kernel)
    page = opened.page
    update = page.locator("#update-page")
    version["now"] = "second"
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(update).to_be_enabled()

    select(answer(page), "sends", "twice")
    expect(bar(page)).to_be_visible()
    expect(update).to_be_enabled()
    page.locator("#chat textarea").fill("About this passage")
    expect(update).to_be_disabled()
    expect(page.locator("#update-reason")).to_have_text("Send or clear the message to update")
    assert opened.console == []
    opened.close()

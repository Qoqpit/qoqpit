"""The chat's three ways of copying, in a browser against a kernel with the fake harness and
a scripted conversation: Copy in the bar for selected text, the button of each message,
which copies the message as it was written, Markdown and all, and Copy in the head of each
block of code, which copies the code exactly. A message's button shows on hover, on
keyboard focus and always on a touch screen, beside the time and never over it, before the
time of the person's message and after that of an answer; a code's Copy is always shown.
Each is named for a screen reader, says "Copied" in place and to a screen reader, and says
so when the browser refuses, in both themes and at a narrow width; none of them adds to a
message's height."""

from collections.abc import Iterator
from dataclasses import replace
from typing import Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, ViewportSize, expect

from qoqpit.testing.fake_harness import CAPABILITIES, FakeHarness, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests import chat_script
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_selection_page import (
    NARROW,
    REFUSING,
    SPACES,
    WIDE,
    answer,
    arrived,
    bar,
    choose,
    copied,
    create,
    drag,
    spaced,
)

Scheme = Literal["light", "dark"]
CODE = 'def login(form):\n    return check(form["user"], form["password"])'
SPACED_CODE = "first line   \n\n  second line  "
"""The code of SPACES as it stood between its fences: spaces and the blank line kept."""
QUESTION = "Why does the login fail?"
CLIPBOARD = "navigator.clipboard.readText()"
REFUSED = "The browser refused to copy"


@pytest.fixture
def kernel() -> Iterator[Served]:
    harness = FakeHarness(capabilities=replace(CAPABILITIES, terminal=True))
    with served(None, free_port(), harness, place=FakePlace()) as serving:
        spaces = [Takes("Show the spaces"), Says(SPACES, chat_script.usage("s1")), Finishes()]
        create(serving, "Fix the login flow", *chat_script.steps(), *spaces)
        yield serving


def open_page(
    browser: Browser,
    kernel: Served,
    scheme: Scheme = "light",
    size: ViewportSize = WIDE,
    init: str | None = None,
) -> Opened:
    context = browser.new_context(viewport=size, color_scheme=scheme)
    if init is None:
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=kernel.address)
    else:
        context.add_init_script(init)
    opened = Opened(context, kernel.address)
    choose(opened.page, "Fix the login flow")
    expect(spaced(opened.page)).to_contain_text("Keep the spaces")
    arrived(opened.page, "Keep the spaces")
    return opened


def message(page: Page, words: str) -> Locator:
    return page.locator("#chat .msg", has=page.locator(".msg-body", has_text=words))


def message_button(page: Page, words: str) -> Locator:
    return message(page, words).locator(".msg-foot .copy-message")


def code_button(page: Page, words: str) -> Locator:
    return page.locator("#chat .code-block", has_text=words).locator(".copy-code")


def announced(page: Page) -> Locator:
    return page.locator("#chat .chat-view > .chat-announce")


def away(page: Page) -> None:
    page.mouse.move(2, 2)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_three_ways_of_copying_the_message_as_written_the_code_exact_and_the_selection(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    opened = open_page(browser, kernel, scheme)
    page = opened.page

    button = message_button(page, "sends the password")
    expect(button).to_have_accessible_name("Copy the answer")
    expect(button).to_have_attribute("title", "Copy the whole answer, as Markdown")
    away(page)
    expect(button).to_have_css("opacity", "0")
    message(page, "sends the password").hover()
    expect(button).to_have_css("opacity", "1")
    button.click()
    expect(button).to_have_text("Copied")
    expect(announced(page)).to_have_text("Answer copied")
    assert page.evaluate(CLIPBOARD) == chat_script.ANSWER
    away(page)
    expect(button).to_have_text("")
    expect(button).to_have_css("opacity", "0")

    question = message_button(page, QUESTION)
    expect(question).to_have_accessible_name("Copy the message")
    expect(question).to_have_attribute("title", "Copy the whole message")
    message(page, QUESTION).hover()
    question.click()
    expect(question).to_have_text("Copied")
    expect(announced(page)).to_have_text("Message copied")
    assert page.evaluate(CLIPBOARD) == QUESTION

    code = code_button(page, "def login")
    expect(code).to_have_accessible_name("Copy the code")
    expect(code).to_have_attribute("title", "Copy the code")
    expect(code.locator("xpath=..")).to_have_class("code-head")
    expect(code.locator("xpath=..")).to_have_text("pythonCopy")
    away(page)
    expect(code).to_have_css("opacity", "1")
    code.click()
    expect(code).to_have_text("Copied")
    expect(announced(page)).to_have_text("Code copied")
    assert page.evaluate(CLIPBOARD) == CODE
    expect(code).to_have_text("Copy")
    spaces = code_button(page, "first line")
    page.locator("#chat .code-block", has_text="first line").hover()
    spaces.click()
    expect(spaces).to_have_text("Copied")
    assert page.evaluate(CLIPBOARD) == SPACED_CODE
    message(page, "Keep the spaces").hover()
    message_button(page, "Keep the spaces").click()
    expect(message_button(page, "Keep the spaces")).to_have_text("Copied")
    assert page.evaluate(CLIPBOARD) == SPACES

    drag(page, answer(page), "login form sends", "password")
    assert copied(page) == "login form sends the password"
    expect(bar(page)).to_be_hidden()
    assert opened.console == []
    opened.close()


def test_the_keyboard_reaches_a_message_button_shown_while_focused_and_enter_copies(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    away(page)
    page.locator("#chat .chat-list").focus()
    page.keyboard.press("Tab")
    button = message_button(page, QUESTION)
    expect(button).to_be_focused()
    expect(button).to_have_css("opacity", "1")
    page.keyboard.press("Enter")
    expect(button).to_have_text("Copied")
    expect(announced(page)).to_have_text("Message copied")
    assert page.evaluate(CLIPBOARD) == QUESTION

    code = code_button(page, "def login")
    code.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    expect(code).to_be_focused()
    expect(code).to_have_css("opacity", "1")
    page.keyboard.press("Enter")
    expect(code).to_have_text("Copied")
    assert page.evaluate(CLIPBOARD) == CODE
    opened.close()


def test_on_a_touch_screen_the_buttons_are_always_shown(browser: Browser, kernel: Served) -> None:
    context = browser.new_context(viewport=NARROW, has_touch=True, is_mobile=True)
    opened = Opened(context, kernel.address)
    page = opened.page
    assert page.evaluate("matchMedia('(hover: none)').matches")
    choose(page, "Fix the login flow")
    expect(spaced(page)).to_contain_text("Keep the spaces")
    arrived(page, "Keep the spaces")
    expect(message_button(page, QUESTION)).to_have_css("opacity", "1")
    expect(message_button(page, "sends the password")).to_have_css("opacity", "1")
    expect(code_button(page, "def login")).to_have_css("opacity", "1")
    opened.close()


def test_a_refused_copy_is_said_in_place_and_never_as_copied(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel, init=REFUSING)
    page = opened.page

    message(page, "sends the password").hover()
    button = message_button(page, "sends the password")
    button.click()
    expect(button).to_have_text(REFUSED)
    expect(button).to_have_attribute("data-said", "refused")
    expect(announced(page)).to_have_text(REFUSED)
    expect(page.get_by_text("Copied", exact=True)).to_have_count(0)

    page.locator("#chat .code-block", has_text="def login").hover()
    code = code_button(page, "def login")
    code.click()
    expect(code).to_have_text(REFUSED)
    expect(code).to_have_attribute("data-said", "refused")
    expect(page.get_by_text("Copied", exact=True)).to_have_count(0)
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_at_a_narrow_width_the_buttons_stay_in_place_beside_the_time_and_the_speak_button(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    opened = open_page(browser, kernel, scheme, NARROW)
    page = opened.page
    # The speak button is shown where the browser can read aloud; shown here to be measured.
    page.evaluate(
        "for (const read of document.querySelectorAll('#chat .voice-read')) read.hidden = false"
    )
    for words in ["sends the password", QUESTION]:
        node = message(page, words)
        node.scroll_into_view_if_needed()
        node.hover()
        button = message_button(page, words)
        button.click()
        expect(button).to_have_text("Copied")
        boxes = node.evaluate(
            """(node) => {
                const box = (part) => {
                    const r = part.getBoundingClientRect();
                    return [r.left, r.top, r.right, r.bottom];
                };
                return {
                    button: box(node.querySelector('.copy-message')),
                    others: [...node.querySelectorAll('.msg-foot > :not(.copy-message)')]
                        .filter((part) => !part.hidden).map(box),
                    chat: box(document.querySelector('#chat .chat-list')),
                };
            }"""
        )
        left, top, right, bottom = boxes["button"]
        chat = boxes["chat"]
        assert chat[0] <= left, boxes
        assert right <= chat[2], boxes
        assert boxes["others"], boxes
        for other in boxes["others"]:
            meets = left < other[2] and right > other[0] and top < other[3] and bottom > other[1]
            assert not meets, boxes

    block = page.locator("#chat .code-block", has_text="def login")
    block.scroll_into_view_if_needed()
    block.hover()
    code = code_button(page, "def login")
    code.click()
    expect(code).to_have_text("Copied")
    inside = block.evaluate(
        """(block) => {
            const b = block.getBoundingClientRect();
            const c = block.querySelector('.copy-code').getBoundingClientRect();
            return c.left >= b.left && c.right <= b.right && c.top >= b.top && c.bottom <= b.bottom;
        }"""
    )
    assert inside
    opened.close()


@pytest.mark.parametrize("size", [WIDE, NARROW])
def test_the_buttons_keep_the_foot_in_order_and_add_nothing_to_a_message_height(
    browser: Browser, kernel: Served, size: ViewportSize
) -> None:
    opened = open_page(browser, kernel, size=size)
    page = opened.page
    page.evaluate(
        "for (const read of document.querySelectorAll('#chat .voice-read')) read.hidden = false"
    )
    order = page.evaluate(
        """() => Object.fromEntries(['person', 'agent'].map((kind) => {
            const foot = document.querySelector(`#chat .msg.${kind} > .msg-foot`);
            const parts = [...foot.children].map((part) => part.classList.contains('msg-time')
                ? 'time' : part.classList.contains('copy-message') ? 'copy' : 'read');
            return [kind, parts];
        }))"""
    )
    assert order == {"person": ["copy", "time"], "agent": ["time", "copy", "read"]}
    heights = page.evaluate(
        """() => {
            const items = [...document.querySelectorAll('#chat .msg')];
            const measure = () => items.map((item) => item.getBoundingClientRect().height);
            const kept = measure();
            for (const button of document.querySelectorAll('#chat .copy-button')) button.remove();
            return { kept, bare: measure() };
        }"""
    )
    assert heights["kept"] == heights["bare"]
    opened.close()

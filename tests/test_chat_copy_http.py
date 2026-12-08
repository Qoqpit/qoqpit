"""The chat's copy buttons where the page has no clipboard API: the page opened over plain
HTTP under a name other than localhost, so not a secure context. A click or Enter on the
button of a message or of a block of code carries its text in the browser's copy event and
says "Copied"; a copy the browser does not make is said as refused. The clipboard is never
read and no permission is granted."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests import chat_script
from tests.kernel import free_port
from tests.page import Served, served
from tests.test_chat_copy_page import (
    CODE,
    QUESTION,
    REFUSED,
    SPACED_CODE,
    announced,
    code_button,
    message,
    message_button,
)
from tests.test_chat_selection_http import NAME, NOT_MADE, RECORD, carried, named, page_over_http
from tests.test_chat_selection_page import SPACES, create

__all__ = ["named"]


@pytest.fixture
def kernel() -> Iterator[Served]:
    port = free_port()
    with served(None, port, FakeHarness(), browser_origin=f"http://{NAME}:{port}") as serving:
        spaces = [Takes("Show the spaces"), Says(SPACES, chat_script.usage("s1")), Finishes()]
        create(serving, "Fix the login flow", *chat_script.steps(), *spaces)
        yield serving


def test_over_plain_http_the_buttons_carry_the_text_on_a_click_and_on_enter(
    named: Browser, kernel: Served
) -> None:
    opened = page_over_http(named, kernel, "light", RECORD, last="Keep the spaces")
    page = opened.page

    message(page, "sends the password").hover()
    button = message_button(page, "sends the password")
    button.click()
    expect(button).to_have_text("Copied")
    expect(announced(page)).to_have_text("Answer copied")
    assert carried(page) == [chat_script.ANSWER]

    page.locator("#chat .code-block", has_text="first line").hover()
    code_button(page, "first line").click()
    expect(code_button(page, "first line")).to_have_text("Copied")
    assert carried(page) == [chat_script.ANSWER, SPACED_CODE]

    page.locator("#chat .chat-list").focus()
    page.keyboard.press("Tab")
    question = message_button(page, QUESTION)
    expect(question).to_be_focused()
    page.keyboard.press("Enter")
    expect(question).to_have_text("Copied")
    code = code_button(page, "def login")
    code.focus()
    page.keyboard.press("Enter")
    expect(code).to_have_text("Copied")
    assert carried(page) == [chat_script.ANSWER, SPACED_CODE, QUESTION, CODE]
    assert opened.console == []
    opened.close()


def test_over_plain_http_a_copy_not_made_is_said_as_refused(named: Browser, kernel: Served) -> None:
    opened = page_over_http(named, kernel, "light", f"{RECORD}\n{NOT_MADE}", last="Keep the spaces")
    page = opened.page

    message(page, QUESTION).hover()
    button = message_button(page, QUESTION)
    button.click()
    expect(button).to_have_text(REFUSED)
    expect(announced(page)).to_have_text(REFUSED)
    page.locator("#chat .code-block", has_text="def login").hover()
    code_button(page, "def login").click()
    expect(code_button(page, "def login")).to_have_text(REFUSED)
    expect(page.get_by_text("Copied", exact=True)).to_have_count(0)
    assert carried(page) == []
    opened.close()

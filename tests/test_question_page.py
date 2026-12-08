"""The question card in a browser, against a kernel with the claude-code plugin in a fake
place: Claude Code's permission and question shown with its own choices, answered from the
card with the keyboard or the person's words, and said in the chat; the card's keys and the
page's shortcuts never meet."""

import time
from collections.abc import Iterator
from typing import Literal

import pytest
from playwright.sync_api import Browser, ViewportSize, expect

from qoqpit.kernel.harnesses import Running
from qoqpit.kernel.places import PLACES
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import create
from tests.test_claude_code_questions import ClaudeQuestions

Scheme = Literal["light", "dark"]
WIDE: ViewportSize = {"width": 1280, "height": 800}
NARROW: ViewportSize = {"width": 640, "height": 800}


@pytest.fixture
def kernel() -> Iterator[Served]:
    with served(None, free_port(), FakeHarness()) as serving:
        yield serving


def asking(kernel: Served, kind: str) -> ClaudeQuestions:
    """A Claude Code session named Probe whose agent asks a question of `kind`."""
    params = {"harness": "claude-code", "place": "fake", "folder": "/work", "name": "Probe"}
    id = kernel.call("kernel.sessions.create", params)["id"]

    async def ask() -> ClaudeQuestions:
        assert kernel.kernel is not None
        record = kernel.kernel.sessions.record(id)
        assert record.launch is not None
        place = kernel.kernel.contributions.of(PLACES)["fake"].implementation
        assert isinstance(place, FakePlace)
        driver = ClaudeQuestions(place, Running(id, record.launch.launch(), record.terminal))
        await driver.ask(kind)
        return driver

    driver: ClaudeQuestions = kernel.run(ask)
    return driver


def typed(driver: ClaudeQuestions, wanted: bytes) -> bytes:
    """What was typed into the terminal once it is `wanted`, or after ten seconds; the
    card goes as the answer begins, before its last key."""
    deadline = time.monotonic() + 10
    while driver.typed() != wanted and time.monotonic() < deadline:
        time.sleep(0.05)
    return driver.typed()


def opened_on(
    browser: Browser, kernel: Served, scheme: Scheme = "light", size: ViewportSize = WIDE
) -> Opened:
    opened = Opened(browser.new_context(color_scheme=scheme, viewport=size), kernel.address)
    opened.row("Probe").click()
    if size == NARROW:
        opened.page.get_by_role("radio", name="Chat").click()
    return opened


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_permission_is_answered_from_its_card_with_the_keyboard(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    driver = asking(kernel, "permission")
    opened = opened_on(browser, kernel, scheme)
    page = opened.page
    card = page.get_by_role("group", name="Bash command")
    expect(card).to_be_visible()
    expect(card.locator(".question-kind")).to_have_text("Permission requested")
    expect(card.locator(".question-action")).to_have_text("mkdir probe-dir")
    expect(card.locator(".question-choice.primary")).to_have_count(1)
    expect(card.locator(".question-choice.primary .question-label")).to_have_text("Yes")
    expect(card.locator(".question-choice.wider")).to_have_count(2)
    box = page.get_by_role("textbox", name="Message")
    expect(box).to_have_attribute(
        "placeholder", "A message you send now waits until the question above is answered"
    )
    box.fill("Then run the tests")

    card.locator(".question-choice").first.focus()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")

    expect(card).to_be_hidden()
    expect(page.locator(".question-sending")).to_have_text("Answered “No” from the chat.")
    assert typed(driver, b"4") == b"4"
    kernel.run(driver.answer_in_terminal)
    expect(page.locator(".question")).to_be_hidden()
    notice = page.locator(".chat-notice", has_text="Answered from the chat")
    expect(notice).to_have_text("Answered from the chat with “No”. Bash command: mkdir probe-dir")
    expect(box).to_have_value("Then run the tests")
    opened.close()


def test_a_question_takes_the_persons_own_words_on_a_narrow_screen(
    browser: Browser, kernel: Served
) -> None:
    driver = asking(kernel, "question")
    opened = opened_on(browser, kernel, "dark", NARROW)
    page = opened.page
    card = page.get_by_role("group", name="Ask · Create file")
    expect(card.locator(".question-text")).to_have_text(
        "Create an empty file probe.txt in this folder?"
    )
    expect(card.locator(".question-choice.primary")).to_have_count(0)
    width = card.evaluate("(node) => node.scrollWidth <= node.clientWidth")

    card.get_by_role("textbox", name="Answer in your own words").fill("Use the other file")
    card.get_by_role("textbox", name="Answer in your own words").press("Enter")

    expect(card).to_be_hidden()
    assert width is True
    wanted = b"\x1b[B\x1b[BUse the other file\r\n"
    assert typed(driver, wanted) == wanted
    opened.close()


def test_the_cards_keys_and_the_page_shortcuts_never_meet(browser: Browser, kernel: Served) -> None:
    create(kernel, "Other")
    driver = asking(kernel, "permission")
    opened = opened_on(browser, kernel)
    page = opened.page
    card = page.get_by_role("group", name="Bash command")
    box = page.get_by_role("textbox", name="Message")
    rows = page.locator(".row").all_inner_texts()
    place = next(i for i, row in enumerate(rows) if "Other" in row)

    card.locator(".question-choice").first.focus()
    page.keyboard.press(f"Control+Digit{place + 1}")
    expect(page.locator("#title")).to_have_text("Other")
    opened.row("Probe").locator(".row-main").click()
    card.locator(".question-choice").first.focus()
    page.keyboard.press("Alt+KeyK")
    expect(box).to_be_focused()
    page.keyboard.press("Digit4")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowDown")
    page.wait_for_timeout(300)
    typed_before = driver.typed()
    expect(box).to_have_value("4")
    expect(card).to_be_visible()

    card.locator(".question-choice").first.focus()
    page.keyboard.press("Digit4")

    expect(card).to_be_hidden()
    assert typed_before == b""
    assert typed(driver, b"4") == b"4"
    opened.close()

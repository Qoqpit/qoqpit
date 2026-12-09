"""The message field's plus and the order of its row, as the Ona cockpit's, in a browser against
a kernel with a fake harness that copies conversations: the plus's menu over it with Attach a
file, Fork the conversation and Create side chat, opened with the focus left in the field and
closed by Escape, a click outside or a scroll; Attach a file alone where the harness copies
no conversation; the side chat's own plus with Attach a file only; and the row's plus, voice
conversation, dictation and answer length, in that order."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_copying import CopyingFakeHarness
from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.messages import place
from tests.page import Opened, Served, catch_file_choosers, served
from tests.test_chat_page import Scheme
from tests.test_page_compose import box
from tests.test_page_side_chat import answer, opened, start
from tests.test_voice_page import STAND_INS

NAME = "Release notes"
ATTACH = re.compile(r"^Attach a fileUp to ")
FORK = "Fork the conversation"


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    """A kernel whose sessions ask for the default length, Very short."""
    harness = CopyingFakeHarness(answer=answer)
    with served(tmp_path / "data", free_port(), harness, place=place()) as serving:
        yield serving


@pytest.fixture
def shown(browser: Browser, kernel: Served) -> Iterator[Opened]:
    start(kernel, NAME)
    shown = opened(browser, kernel, NAME)
    yield shown
    shown.close()


def shown_menu(page: Page) -> Locator:
    return page.locator(".plus-menu:not([hidden])")


def test_the_plus_opens_its_menu_over_it_and_leaves_the_focus_in_the_field(
    shown: Opened,
) -> None:
    page = shown.page
    catch_file_choosers(page)
    field, plus = page.locator("#chat .chat-text"), page.locator("#chat .compose-attach")
    expect(plus).to_have_attribute("aria-label", "Attach a file or fork the conversation")
    field.focus()
    plus.click()
    menu = page.get_by_role("menu", name="Attach or start")
    expect(menu.locator(".menu-label")).to_have_text([ATTACH, FORK, "Create side chat"])
    expect(field).to_be_focused()
    expect(plus).to_have_attribute("aria-expanded", "true")
    assert box(menu)["y"] + box(menu)["height"] <= box(plus)["y"]

    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(field).to_be_focused()
    expect(page.locator("#chat button.stop")).to_be_hidden()

    plus.click()
    page.evaluate("document.dispatchEvent(new Event('scroll'))")
    expect(menu).to_be_hidden()
    plus.click()
    page.locator("#chat .chat-list").click(position={"x": 20, "y": 20})
    expect(menu).to_be_hidden()

    plus.focus()
    page.keyboard.press("Enter")
    expect(menu.get_by_role("menuitem", name=re.compile("^Attach a file"))).to_be_focused()
    with page.expect_file_chooser() as chooser:
        page.keyboard.press("Enter")
    assert chooser.value.is_multiple()
    expect(menu).to_be_hidden()


def test_create_side_chat_is_offered_while_the_session_has_none_and_never_in_a_side_chat(
    shown: Opened,
) -> None:
    page = shown.page
    page.locator("#chat .compose-attach").click()
    page.get_by_role("menuitem", name="Create side chat").click()
    side = page.locator("#side-chat")
    expect(side).to_be_visible()

    side.locator(".compose-attach").click()
    expect(shown_menu(page).locator(".menu-label")).to_have_text([ATTACH])
    page.keyboard.press("Escape")
    expect(shown_menu(page)).to_have_count(0)
    page.locator("#chat .compose-attach").click()
    expect(shown_menu(page).locator(".menu-label")).to_have_text([ATTACH, FORK])


def test_fork_the_conversation_opens_the_fork_form_for_the_session_shown(shown: Opened) -> None:
    page = shown.page
    page.locator("#chat .compose-attach").click()
    page.get_by_role("menuitem", name=FORK).click()
    dialog = page.locator("#fork-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_label("Name", exact=True)).to_have_value(f"{NAME} (copy)")
    expect(shown_menu(page)).to_have_count(0)


def test_only_attach_a_file_is_offered_where_the_harness_copies_no_conversation(
    browser: Browser, tmp_path: Path
) -> None:
    harness = FakeHarness(answer=answer)
    with served(tmp_path / "data", free_port(), harness, place=place()) as kernel:
        start(kernel, NAME)
        shown = opened(browser, kernel, NAME)
        shown.page.locator("#chat .compose-attach").click()
        expect(shown_menu(shown.page).locator(".menu-label")).to_have_text([ATTACH])
        shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_row_stands_in_the_cockpits_order_with_the_length_as_an_icon(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    start(kernel, NAME)
    context = browser.new_context(color_scheme=scheme, locale="en-US")
    context.add_init_script(STAND_INS.read_text())
    shown = Opened(context, kernel.address)
    shown.row(NAME).locator(".row-main").click()
    page = shown.page
    expect(page.locator("#chat .msg.agent")).to_have_count(1)
    tools = page.locator("#chat .compose-tools button:visible")
    expect(tools).to_have_count(4)
    names = tools.evaluate_all("(buttons) => buttons.map((b) => b.getAttribute('aria-label'))")
    assert names == [
        "Attach a file or fork the conversation",
        "Talk to this session",
        "Dictate",
        "Answer length: Very short, up to 500 characters",
    ]
    length = page.locator("#chat .compose-length")
    expect(length).to_have_text("")
    expect(length).to_have_attribute("data-length", "veryShort")
    tinted = length.evaluate("(node) => getComputedStyle(node).backgroundColor")
    length.click()
    page.get_by_role("menuitem", name=re.compile(r"^Regular")).click()
    expect(length).to_have_attribute("data-length", "regular")
    expect(length).to_have_attribute("title", "Answer length: Regular")
    page.locator("#chat .chat-text").focus()
    plain = length.evaluate("(node) => getComputedStyle(node).backgroundColor")
    assert tinted != plain
    shown.close()

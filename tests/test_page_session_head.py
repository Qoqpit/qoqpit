"""The session's card and its head in a browser against a kernel with the fake harness: the
card on its gutter, lit while the person works in it, a quiet head of 44 pixels with no fill,
the mark as Switch agent and the state in words, whose buttons fade in under the pointer and
the focus and keep their names, the views as the cockpit's one button and its menu and in
the menu, no word cut at 900 pixels, a telephone's head of 52 pixels with the name over the
state and no button under 40, the views' button and the notes in its menu, and the actions a
session's row and head share: Open in a new window, Show files, Properties, which copies the
session's id, and F2 to rename."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, FloatRect, Locator, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.head import expect_view, head_menu, shown_view, view_button, view_menu
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.sessions import IN_A_TERMINAL

Scheme = Literal["light", "dark"]
NAME = "Fix the login redirect"

HEAD = """() => {
    const box = (node) => node.getBoundingClientRect();
    const card = document.querySelector('.main');
    const bar = document.querySelector('.bar');
    const shown = [...bar.querySelectorAll('button, h1')].filter((n) => n.offsetParent);
    const buttons = shown.filter((n) => n.matches('button') && !n.closest('.view-group'));
    const words = [...bar.querySelectorAll('.tb-label, .note-tab-title')]
        .filter((n) => n.offsetParent && !n.closest('#open-files'));
    return {
        card: [box(card).left - box(document.querySelector('.sidebar')).right,
               box(card).top, innerHeight - box(card).bottom],
        head: box(bar).height,
        cut: words.filter((n) => n.scrollWidth > n.clientWidth).map((n) => n.textContent),
        inside: shown.every((n) => box(n).left >= box(bar).left && box(n).right <= box(bar).right),
        smallest: Math.min(...buttons.map((n) => Math.min(box(n).width, box(n).height))),
        views: [...bar.querySelectorAll('#views button')].filter((n) => n.offsetParent).length,
        notes: bar.querySelector('#notes').offsetParent !== null,
        lines: [box(bar.querySelector('#title')).bottom
                <= box(bar.querySelector('#session-state')).top + 1],
    };
}"""

QUIET = ["#notes", ".bar-sep", "#views", "#open-files", "#focus-mode"]


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def session(kernel: Served, name: str = NAME) -> dict[str, Any]:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": name}
    made: dict[str, Any] = kernel.call("kernel.sessions.create", params)
    return made


def opened_on(
    browser: Browser, kernel: Served, scheme: Scheme = "light", width: int = 1440, height: int = 900
) -> Opened:
    context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
    return Opened(context, kernel.address)


def box(element: Locator) -> FloatRect:
    found = element.bounding_box()
    assert found is not None
    return found


def chosen(opened: Opened, name: str = NAME) -> Page:
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened.page


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_card_sits_on_its_gutter_and_its_edge_is_lit_while_the_person_works_in_it(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    made = session(kernel)
    kernel.call("kernel.notes.create", {"title": "Release checklist", "content": "<p>Go</p>"})
    kernel.call("kernel.notes.attach", {"id": "release-checklist", "session": made["id"]})
    opened = opened_on(browser, kernel, scheme)
    page = chosen(opened)
    bar = page.locator(".bar")
    card = page.locator(".main")
    page.locator(".sidebar .side-head").first.click()
    expect(card).not_to_have_class(re.compile(r"\bfocused\b"))
    grey = card.evaluate("(card) => getComputedStyle(card).borderTopColor")
    page.locator("#chat .chat-text").click()
    expect(card).to_have_class(re.compile(r"\bfocused\b"))
    ground = bar.evaluate("(bar) => getComputedStyle(bar).backgroundColor")
    line = bar.evaluate("(bar) => getComputedStyle(bar).borderBottomWidth")
    surface = card.evaluate("(card) => getComputedStyle(card).backgroundColor")
    edge = card.evaluate("(card) => getComputedStyle(card).borderTopColor")
    state = opened.row(NAME).locator(".dot").get_attribute("data-state")
    expect(page.locator("#session-dot")).to_have_attribute("data-state", state or "")
    expect_view(page, "Chat")
    expect(shown_view(page)).to_have_attribute("title", re.compile("^Chat view"))
    names = view_menu(page).locator(".menu-label").all_text_contents()
    page.keyboard.press("Escape")
    expect(page.locator("#open-files")).to_have_text("Files")
    measured = page.evaluate(HEAD)
    opened.close()

    assert grey != edge
    assert (ground, line) == (surface, "0px")
    assert edge != "rgba(0, 0, 0, 0)"
    assert measured["card"] == [8, 8, 8]
    assert measured["head"] == 44
    assert measured["cut"] == []
    assert measured["inside"] is True
    assert names == ["Terminal", "Chat", "Chat and terminal", "Chat and note"]
    assert (measured["views"], measured["notes"]) == (1, True)


def test_the_quiet_head_shows_its_buttons_under_the_pointer_and_the_focus_only(
    browser: Browser, kernel: Served
) -> None:
    made = session(kernel)
    kernel.call("kernel.notes.create", {"title": "Release checklist", "content": "<p>Go</p>"})
    kernel.call("kernel.notes.attach", {"id": "release-checklist", "session": made["id"]})
    opened = opened_on(browser, kernel)
    page = chosen(opened)
    switch = page.locator("#session-switch")
    expect(switch).to_have_accessible_name("Fake. Switch agent")
    expect(switch).to_have_attribute("aria-haspopup", "menu")
    expect(page.locator("#session-mark")).to_be_hidden()
    expect(page.locator("#session-state")).to_have_text(re.compile("^(Starting|Idle)$"))
    expect(page.locator("#session-state")).not_to_have_attribute("aria-hidden", "true")
    expect(page.locator("#session-dot")).to_have_attribute("aria-hidden", "true")
    page.locator("#chat .chat-text").click()
    page.mouse.move(4, 896)
    for selector in QUIET:
        expect(page.locator(f".bar {selector}")).to_have_css("opacity", "0")
    expect(page.locator("#session-menu")).to_have_css("opacity", "1")
    expect(page.locator(".bar #session-sleep")).to_have_css("opacity", "0")
    expect(page.get_by_role("button", name="Attach a note")).to_have_count(1)
    expect(page.get_by_role("button", name="View: Chat")).to_have_count(1)
    page.locator(".bar h1").hover()
    for selector in [*QUIET, "#session-sleep"]:
        expect(page.locator(f".bar {selector}")).to_have_css("opacity", "1")
    page.mouse.move(4, 896)
    expect(page.locator(".bar #views")).to_have_css("opacity", "0")
    page.locator("#title").focus()
    page.keyboard.press("Tab")
    expect(page.locator(".bar #notes")).to_have_css("opacity", "1")
    page.locator("#chat .chat-text").click()
    page.mouse.move(4, 896)
    menu = head_menu(page)
    expect(page.locator(".bar #views")).to_have_css("opacity", "1")
    expect(menu.get_by_role("menuitemradio", name="Chat", exact=True)).to_have_attribute(
        "aria-checked", "true"
    )
    menu.get_by_role("menuitem", name="Chat and terminal").click()
    expect(page.locator("#workspace")).to_have_attribute("data-view", "both")
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_views_button_opens_their_menu_under_it_as_the_cockpit_s(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    session(kernel)
    opened = opened_on(browser, kernel, scheme)
    page = chosen(opened)
    button = shown_view(page)
    expect(button).to_have_attribute("aria-haspopup", "menu")
    expect(button.locator("svg")).to_have_count(2)
    shown, chevron = box(button.locator("svg").first), box(button.locator("svg").last)
    assert chevron["x"] >= shown["x"] + shown["width"] - 1
    assert abs(chevron["y"] + chevron["height"] / 2 - shown["y"] - shown["height"] / 2) <= 1
    button.click()
    menu = page.get_by_role("menu", name="View")
    labels = ["Terminal", "Chat", "Chat and terminal", "Chat and note"]
    expect(menu.locator(".menu-label")).to_have_text(labels)
    expect(menu.locator(".menu-key")).to_have_text(["Alt+G", "Alt+H", "Alt+J", "Alt+M"])
    expect(menu.locator(".menu-row svg:first-child")).to_have_count(4)
    current = menu.get_by_role("menuitemradio")
    expect(current).to_have_accessible_name("Chat")
    expect(current).to_be_focused()
    expect(button).to_have_attribute("aria-expanded", "true")
    under, right = box(menu), box(button)
    assert under["y"] >= right["y"] + right["height"]
    assert abs(under["x"] + under["width"] - right["x"] - right["width"]) <= 1

    page.keyboard.press("ArrowUp")
    expect(menu.locator(".menu-row").first).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(button).to_be_focused()
    page.keyboard.press("Enter")
    expect(current).to_be_focused()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(menu).to_be_hidden()
    expect_view(page, "Chat and terminal")
    expect(page.locator("#terminal")).to_be_visible()

    button.click()
    page.locator("#chat .chat-list").click(position={"x": 20, "y": 20})
    expect(menu).to_be_hidden()
    page.keyboard.press("Alt+KeyG")
    expect_view(page, "Terminal")
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_at_900_pixels_the_head_keeps_its_icons_and_cuts_no_word(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    made = session(kernel, "Find out why the nightly import of the partner catalogue stops")
    kernel.call("kernel.notes.create", {"title": "Release checklist", "content": "<p>Go</p>"})
    kernel.call("kernel.notes.attach", {"id": "release-checklist", "session": made["id"]})
    opened = opened_on(browser, kernel, scheme, width=900)
    page = chosen(opened, made["name"])
    expect(view_button(page, "Terminal")).to_have_attribute("aria-keyshortcuts", "Alt+G")
    page.keyboard.press("Escape")
    measured = page.evaluate(HEAD)
    opened.close()

    assert measured["head"] == 44
    assert measured["cut"] == []
    assert measured["inside"] is True
    assert measured["views"] == 1


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_on_a_telephone_the_head_is_52_pixels_and_its_menu_holds_the_views_and_notes(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    made = session(kernel)
    kernel.call("kernel.notes.create", {"title": "Release checklist", "content": "<p>Go</p>"})
    kernel.call("kernel.notes.attach", {"id": "release-checklist", "session": made["id"]})
    opened = opened_on(browser, kernel, scheme, width=390, height=844)
    page = chosen(opened)
    measured = page.evaluate(HEAD)
    menu = head_menu(page)
    chat = menu.get_by_role("menuitemradio", name="Chat", exact=True)
    expect(chat).to_have_attribute("aria-checked", "true")
    expect(menu.get_by_role("menuitem", name="Chat and terminal")).to_have_count(0)
    menu.get_by_role("menuitem", name="Terminal", exact=True).click()
    expect(page.locator("#workspace")).to_have_attribute("data-view", "terminal")
    head_menu(page).get_by_role("menuitem", name="Release checklist").click()
    expect(page.locator("#workspace")).to_have_attribute("data-view", "note")
    opened.close()

    assert measured["card"][1:] == [0, 0]
    assert measured["head"] == 52
    assert measured["lines"] == [True]
    assert measured["smallest"] >= 40
    assert measured["inside"] is True
    assert (measured["views"], measured["notes"]) == (0, False)


def test_a_rows_menu_opens_the_session_in_a_new_window_shows_its_files_and_its_properties(
    browser: Browser, kernel: Served
) -> None:
    made = session(kernel)
    session(kernel, "Other")
    opened = opened_on(browser, kernel)
    page = chosen(opened, "Other")
    page.evaluate("navigator.clipboard.writeText = async (text) => { window.copied = text; }")
    row = opened.row(NAME)
    row.click(button="right")
    menu = page.get_by_role("menu", name=f"Actions for {NAME}")
    expect(menu.locator(".menu-row")).to_contain_text(
        ["Rename", "Open in a new window", "Move to a group", "Show files", "Properties", "End…"]
    )
    expect(menu.get_by_role("menuitem", name=re.compile("^Rename"))).to_contain_text("F2")
    with opened.context.expect_page() as opening:
        menu.get_by_role("menuitem", name="Open in a new window").click()
    other = opening.value
    expect(other.locator("#title")).to_have_text(NAME)
    assert "session=" not in other.url

    row.click(button="right")
    menu.get_by_role("menuitem", name="Properties").click()
    properties = page.get_by_role("dialog", name="Properties")
    properties.get_by_role("button", name="Copy session ID").click()
    expect(properties.get_by_role("status")).to_have_text("Session ID copied")
    assert page.evaluate("window.copied") == made["id"]
    page.keyboard.press("Escape")
    expect(properties).to_be_hidden()
    expect(row.locator(".row-main")).to_be_focused()

    row.click(button="right")
    menu.get_by_role("menuitem", name="Show files").click()
    expect(page.locator("#title")).to_have_text(NAME)
    expect(page.locator("#files")).to_be_visible()
    expect(page.locator("#open-files")).to_have_attribute("aria-pressed", "true")

    row.locator(".row-main").focus()
    page.keyboard.press("F2")
    field = page.get_by_role("textbox", name=f"New name for {NAME}")
    expect(field).to_be_focused()
    field.fill("Fix the redirect")
    field.press("Enter")
    expect(page.locator("#title")).to_have_text("Fix the redirect")
    opened.close()


def test_the_heads_menu_renames_in_the_head_and_ends_the_session(
    browser: Browser, kernel: Served
) -> None:
    session(kernel)
    opened = opened_on(browser, kernel)
    page = chosen(opened)
    head_menu(page).get_by_role("menuitem", name=re.compile("^Rename")).click()
    field = page.locator(".session-title input.rename")
    expect(field).to_be_focused()
    page.keyboard.press("Escape")
    head_menu(page).get_by_role("menuitem", name="End…").click()
    expect(page.get_by_role("dialog", name=f"End “{NAME}”?")).to_be_visible()
    opened.close()

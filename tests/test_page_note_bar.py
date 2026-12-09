"""The bar of a note beside the chat in a browser against a kernel with the fake harness: a
session that holds no note saying what one is for, the title's menu of the session's notes, the
plus that attaches the note to another session, Close, and the whole card with 44 pixel buttons
on a telephone, Read aloud among them where the browser speaks, and History and PDF in More
there, so that the title keeps its room."""

import re

from playwright.sync_api import Browser, Page, ViewportSize, expect

from tests.page import Opened, Served
from tests.test_page_note_notices import ICONS
from tests.test_page_notes import (
    PLAN,
    SECOND,
    choose,
    kernel,
    local,
    more,
    open_plan,
    opened,
    session,
    shown,
    view,
)
from tests.test_voice_page import STAND_INS

__all__ = ["kernel", "local", "opened"]

PHONE: ViewportSize = {"width": 390, "height": 844}
# The bar's icon buttons on a telephone: History and PDF are in More.
PHONE_TOOLS = ["Attach to a session", "Read aloud", "Edit", "More for this note", "Close the note"]
MORE = ["Rename", "Detach from this session", "Delete…"]


def tools(page: Page, scope: str) -> list[list[object]]:
    """The visible icon buttons of a note's bar in `scope`: their names and sizes."""
    bar = page.locator(f"{scope} .note-toolbar button.icon:visible")
    found: list[list[object]] = bar.evaluate_all(
        "(buttons) => buttons.map((b) => [b.ariaLabel, b.offsetWidth, b.offsetHeight])"
    )
    return found


def more_items(page: Page) -> list[str]:
    menu = page.get_by_role("menu", name="More for this note")
    return menu.locator(".menu-label").all_inner_texts()


def test_a_session_without_a_note_says_what_one_is_for_and_starts_one(opened: Opened) -> None:
    page = opened.page
    choose(page, "Reviewer")
    view(page, "Note")
    empty = page.locator("#note .note-empty")
    expect(empty).to_be_visible()
    expect(empty.get_by_role("heading")).to_have_text("No note for this session")
    expect(empty).to_contain_text("A note keeps what you and the agents agree on.")
    expect(page.locator("#note .note-toolbar")).to_be_hidden()
    expect(page.locator("#chat")).to_be_visible()

    empty.get_by_role("button", name="Attach a note").click()
    dialog = page.get_by_role("dialog", name="Attach a note")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    empty.get_by_role("button", name="New note").click()
    page.get_by_role("dialog", name="New note").get_by_role("textbox", name="Title").fill("Review")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Review")).to_be_visible(timeout=SECOND)
    expect(empty).to_be_hidden()
    expect(page.locator(".note-about")).to_have_text(re.compile("^Changed by You · just now$"))


def test_the_title_picks_another_of_the_sessions_notes_and_the_plus_attaches_it(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    open_plan(page, kernel)
    planner = session(kernel, "Planner")
    kernel.call("kernel.notes.create", {"title": "Risks", "content": PLAN, "session": planner})
    page.locator("#note").get_by_role("button", name="Login plan").click()
    menu = page.get_by_role("menu", name="Notes of this session")
    expect(menu.locator(".menu-label")).to_have_text(
        [re.compile("^Login plan"), re.compile("^Risks"), "New note…", "Attach a note…"]
    )
    expect(menu.get_by_role("menuitemradio")).to_have_count(1)
    attach_note, paperclip = page.evaluate(ICONS, ["attach-note", "paperclip"])
    assert attach_note != paperclip
    assert menu.get_by_role("menuitem", name="Attach a note…").locator("svg").inner_html() == (
        attach_note
    )
    assert page.locator("#attach-note svg").inner_html() == attach_note
    menu.get_by_role("menuitem", name=re.compile("^Risks")).click()
    expect(page.get_by_role("heading", name="Risks")).to_be_visible()
    expect(page.locator("#notes .note-tab[aria-current=true]")).to_have_text("Risks")

    page.locator("#note").get_by_role("button", name="Attach to a session").click()
    attach = page.get_by_role("menu", name="Attach to a session")
    expect(attach.locator(".menu-label")).to_have_text(["Reviewer", "Observer"])
    attach.get_by_role("menuitem", name="Observer").click()
    expect(page.locator("#note .note-holders .holder")).to_have_count(2)
    holders = kernel.call("kernel.notes.get", {"id": "risks"})["holders"]
    assert holders == [planner, session(kernel, "Observer")]

    page.locator("#note").get_by_role("button", name="Close the note").click()
    expect(page.locator("#note")).to_be_hidden()
    expect(page.locator("#chat")).to_be_visible()


def test_on_a_telephone_the_note_takes_the_whole_card_with_44_pixel_buttons(
    browser: Browser, kernel: Served
) -> None:
    context = browser.new_context(viewport=PHONE, color_scheme="light")
    context.add_init_script(STAND_INS.read_text())
    opened = Opened(context, kernel.address)
    page = opened.page
    planner = session(kernel, "Planner")
    kernel.call("kernel.notes.create", {"title": "Login plan", "content": PLAN, "session": planner})
    page.locator(".bar > button.icon").first.click()
    choose(page, "Planner")
    page.locator("#session-menu").click()
    page.get_by_role("menuitem", name="Login plan").click()
    expect(shown(page).locator("h1")).to_have_text("Plan")
    expect(page.locator("#chat")).to_be_hidden()
    expect(page.locator("#note")).to_be_visible()
    box = page.locator("#note").bounding_box()
    assert box is not None
    assert box["width"] == 390
    assert tools(page, "#note") == [[name, 44, 44] for name in PHONE_TOOLS]
    expect(page.locator("#note .note-about")).to_have_text("Changed by Another client · just now")
    page.locator("#note").get_by_role("button", name="Close the note").click()
    expect(page.locator("#chat")).to_be_visible()
    expect(page.locator("#note")).to_be_hidden()
    opened.close()


def test_on_a_computer_more_keeps_only_its_own_items(opened: Opened, kernel: Served) -> None:
    page = opened.page
    open_plan(page, kernel)
    page.locator("#note").get_by_role("button", name="More for this note").click()
    assert more_items(page) == MORE
    detach = page.get_by_role("menu", name="More for this note").get_by_role(
        "menuitem", name="Detach from this session"
    )
    assert detach.locator("svg").inner_html() == page.evaluate(ICONS, ["detach-note"])[0]
    expect(page.locator("#note").get_by_role("button", name="History")).to_be_visible()
    expect(page.locator("#note").get_by_role("button", name="Save as PDF")).to_be_visible()


def test_on_a_telephone_history_and_pdf_are_in_more_and_the_title_keeps_its_room(
    browser: Browser, kernel: Served
) -> None:
    kernel.call("kernel.settings.set", {"key": "kernel.pdfBrowser", "value": "/nowhere/chrome"})
    context = browser.new_context(viewport=PHONE, color_scheme="light")
    context.add_init_script(STAND_INS.read_text())
    opened = Opened(context, kernel.address)
    page = opened.page
    planner = session(kernel, "Planner")
    params = {"title": "Login plan", "content": PLAN, "session": planner}
    kernel.call("kernel.notes.create", params)
    page.locator(".bar > button.icon").first.click()
    choose(page, "Planner")
    page.locator("#session-menu").click()
    page.get_by_role("menuitem", name="Login plan").click()
    expect(shown(page).locator("h1")).to_have_text("Plan")
    title = page.locator("#note .note-title-text")
    expect(title).to_have_text("Login plan")
    assert title.evaluate("(text) => text.scrollWidth <= text.clientWidth")

    more(page, "History")
    versions = page.get_by_role("menu", name="Versions of “Login plan”")
    expect(versions).to_be_visible()
    box = versions.bounding_box()
    assert box is not None
    assert box["y"] >= 44
    assert box["x"] + box["width"] <= PHONE["width"]
    # A click outside closes it: on the line under the bar, right of the popover.
    about = page.locator("#note .note-about")
    line = about.bounding_box()
    assert line is not None
    about.click(position={"x": line["width"] - 6, "y": line["height"] / 2})
    expect(versions).to_be_hidden()
    page.locator("#note").get_by_role("button", name="More for this note").click()
    assert more_items(page) == ["History", "Save as PDF", *MORE]
    page.get_by_role("menuitem", name="Save as PDF").click()
    expect(page.locator("#note .note-head > .error")).to_have_text(
        "No PDF: the browser for PDFs, /nowhere/chrome, is not on this computer"
    )

    # The note's own page.
    page.locator(".bar > button.icon").first.click()
    page.locator("#open-notes").click()
    page.locator(".note-row", has_text="Login plan").locator(".note-row-main").click()
    expect(page.frame_locator(".note-page iframe").locator("h1")).to_have_text("Plan")
    names = [name for name, _, _ in tools(page, ".note-page")]
    assert names == ["Attach to a session", "Read aloud", "Edit", "More for this note"]
    page.locator(".note-page").get_by_role("button", name="More for this note").click()
    assert more_items(page) == ["History", "Save as PDF", "Rename", "Delete…"]
    page.get_by_role("menuitem", name="History").click()
    expect(versions).to_be_visible()
    assert opened.console == []
    opened.close()

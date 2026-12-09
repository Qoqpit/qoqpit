"""The bar of a note beside the chat in a browser against a kernel with the fake harness: a
session that holds no note saying what one is for, the title's menu of the session's notes, the
plus that attaches the note to another session, Close, and the whole card with 44 pixel buttons
on a telephone, Read aloud among them where the browser speaks."""

import re

from playwright.sync_api import Browser, expect

from tests.page import Opened, Served
from tests.test_page_notes import (
    PLAN,
    SECOND,
    choose,
    kernel,
    local,
    open_plan,
    opened,
    session,
    shown,
    view,
)
from tests.test_voice_page import STAND_INS

__all__ = ["kernel", "local", "opened"]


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
    expect(page.locator(".note-about")).to_have_text(re.compile("^Changed byYou · just now$"))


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
    context = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme="light")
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
    sizes = page.locator("#note .note-toolbar button.icon").evaluate_all(
        "(buttons) => buttons.map((b) => [b.offsetWidth, b.offsetHeight])"
    )
    assert len(sizes) == 7
    assert all(size == [44, 44] for size in sizes)
    page.locator("#note").get_by_role("button", name="Close the note").click()
    expect(page.locator("#chat")).to_be_visible()
    expect(page.locator("#note")).to_be_hidden()
    opened.close()

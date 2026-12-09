"""The list of every note in a browser against a kernel with the fake harness: the Notes
entry with one line of 32 pixels for each note, a note opened by itself under its bar and then
beside a session that holds it, on a telephone from the sidebar's drawer, which the Notes and
Sessions tabs leave open, and there with its title readable beside Open beside as an icon, a
new note no session holds, the search, a row's menu, and groups made by dragging and from the
menu, the same on two pages and in the light and the dark theme."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, ViewportSize, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, key, place
from tests.page import Opened, Served, served
from tests.sessions import create
from tests.test_voice_page import STAND_INS

SECOND = 1000
PHONE: ViewportSize = {"width": 390, "height": 844}
# A title of twenty characters, its first word long.
LONG = "Retrospective of May"
# Whether the title's first word shows whole before the ellipsis that cuts the rest.
FIRST_WORD_SHOWN = """(title) => {
    const text = title.firstChild;
    const range = document.createRange();
    range.setStart(text, 0);
    range.setEnd(text, text.data.indexOf(' '));
    const word = range.getBoundingClientRect();
    const style = getComputedStyle(title);
    const end = title.getBoundingClientRect().right - parseFloat(style.paddingRight);
    const measure = document.createElement('canvas').getContext('2d');
    measure.font = style.font;
    return word.width > 0 && word.right + measure.measureText('…').width <= end;
}"""


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def kernel(tmp_path: Path, local: FakePlace) -> Iterator[Served]:
    async def prepare(kernel: Kernel) -> None:
        for name in ("Planner", "Reviewer", "Observer"):
            await create(kernel, place="local", name=name)

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def session(kernel: Served, name: str) -> str:
    sessions = kernel.call("kernel.sessions.list")["sessions"]
    found: str = next(each["id"] for each in sessions if each["name"] == name)
    return found


def written(kernel: Served, local: FakePlace, title: str, by: str, **more: str) -> Any:
    """A note the agent of the session `by` creates."""
    params = {"title": title, "content": f"<h1>{title}</h1>"}
    params["key"] = key(local, session(kernel, by))
    return kernel.call("kernel.notes.create", params | more)


def notes(page: Page) -> Locator:
    page.locator("#open-notes").click()
    expect(page.get_by_role("region", name="Every note")).to_be_visible()
    return page.locator(".note-row")


def row(page: Page, title: str) -> Locator:
    return page.locator(".note-row", has_text=title)


def titles(page: Page) -> Locator:
    return page.locator(".note-row-title")


def test_the_notes_entry_lists_every_note_and_opens_one_by_itself_then_beside_its_session(
    opened: Opened, kernel: Served, local: FakePlace
) -> None:
    page = opened.page
    written(kernel, local, "Login plan", "Planner")
    review = written(kernel, local, "Review notes", "Reviewer")
    kernel.call("kernel.notes.attach", {"id": review["id"], "session": session(kernel, "Planner")})
    kernel.call("kernel.notes.create", {"title": "Loose idea", "content": "<p>Idea</p>"})

    rows = notes(page)
    expect(page.locator("#sessions")).to_be_hidden()
    expect(page.locator("#open-notes")).to_have_attribute("aria-current", "page")
    expect(page.locator("#open-notes .count")).to_have_text("3")
    expect(titles(page)).to_have_text(["Loose idea", "Review notes", "Login plan"])
    expect(rows).to_have_count(3)
    reviewed = row(page, "Review notes")
    heights = rows.evaluate_all("(rows) => rows.map((row) => row.offsetHeight)")
    assert heights == [32, 32, 32]
    expect(reviewed.locator(".note-row-when")).to_have_text("now")
    main = reviewed.locator(".note-row-main")
    expect(main).to_have_accessible_name(
        re.compile("^Review notes.*now · Reviewer\\. Held by Reviewer, Planner$")
    )
    expect(main).to_have_attribute("title", re.compile("written by Reviewer\nHeld by Reviewer"))
    expect(row(page, "Loose idea").locator(".note-row-main")).to_have_accessible_name(
        re.compile("now · another client\\. No session holds it$")
    )
    expect(page.locator(".note-row-new")).to_have_count(3)
    search = page.locator(".note-search")
    assert search.evaluate("(field) => field.offsetHeight") == 32

    reviewed.locator(".note-row-main").click()
    expect(page.locator("#title")).to_have_text("Review notes")
    expect(page.frame_locator(".note-page iframe").locator("h1")).to_have_text("Review notes")
    expect(reviewed).to_have_attribute("aria-current", "true")
    expect(reviewed.locator(".note-row-new")).to_have_count(0)
    expect(page.locator(".note-row-new")).to_have_count(2)
    head = page.locator(".note-page-head")
    expect(head.get_by_role("img", name="Reviewer")).to_be_visible()
    expect(head.get_by_role("img", name="Planner")).to_be_visible()
    expect(head.locator(".note-about")).to_have_text(
        re.compile("^Changed by.*Reviewer · just now$")
    )
    expect(head.locator(".note-about")).to_have_attribute(
        "title", re.compile("^Version 1 · written by Reviewer · ")
    )
    expect(page.locator(".note-page .note-banner")).to_be_hidden()
    assert head.locator(".note-toolbar").evaluate("(bar) => bar.offsetHeight") == 44
    expect(page.locator("#chat")).to_be_hidden()

    head.get_by_role("button", name="Open beside a session").click()
    page.get_by_role("menuitem", name="Planner").click()
    expect(page.locator("#sessions")).to_be_visible()
    expect(page.locator("#title")).to_have_text("Planner")
    expect(page.locator(".note-title")).to_have_text("Review notes")
    expect(page.locator("#chat")).to_be_visible()
    expect(page.get_by_role("region", name="Every note")).to_be_hidden()


def test_on_a_telephone_the_tabs_keep_the_drawer_open_and_a_note_chosen_closes_it(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    written(kernel, local, "Login plan", "Planner")
    opened = Opened(browser.new_context(viewport=PHONE, color_scheme="light"), kernel.address)
    page = opened.page
    sidebar = page.locator(".sidebar")
    page.get_by_role("button", name="Show the sidebar").first.click()
    expect(sidebar).to_be_visible()

    page.locator("#open-notes").click()
    expect(page.get_by_role("region", name="Every note")).to_be_visible()
    expect(sidebar).to_be_visible()
    expect(page.locator(".sidebar-backdrop")).to_be_visible()
    row(page, "Login plan").locator(".note-row-main").click()
    expect(page.frame_locator(".note-page iframe").locator("h1")).to_have_text("Login plan")
    expect(sidebar).to_be_hidden()

    page.get_by_role("button", name="Show the sidebar").first.click()
    page.locator("#show-sessions").click()
    expect(page.locator("#sessions")).to_be_visible()
    expect(sidebar).to_be_visible()
    page.locator("#open-notes").click()
    expect(row(page, "Login plan")).to_be_visible()
    assert opened.console == []
    opened.close()


def test_on_a_telephone_the_notes_page_keeps_its_title_readable_beside_open_beside_as_an_icon(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    written(kernel, local, LONG, "Planner")
    context = browser.new_context(viewport=PHONE, color_scheme="light")
    context.add_init_script(STAND_INS.read_text())
    opened = Opened(context, kernel.address)
    page = opened.page
    page.get_by_role("button", name="Show the sidebar").first.click()
    notes(page)
    row(page, LONG).locator(".note-row-main").click()
    expect(page.frame_locator(".note-page iframe").locator("h1")).to_have_text(LONG)
    head = page.locator(".note-page-head")
    bar = head.locator(".note-toolbar")
    beside = head.get_by_role("button", name="Open beside Planner")
    expect(beside).to_be_visible()
    expect(head.get_by_role("button", name="Read aloud")).to_be_visible()
    assert beside.evaluate("(button) => [button.offsetWidth, button.offsetHeight]") == [44, 44]
    # One line of the head's height that nothing overflows.
    one_line = "(bar) => bar.offsetHeight === parseFloat(getComputedStyle(bar).minHeight)"
    assert bar.evaluate(one_line)
    assert bar.evaluate("(bar) => bar.scrollWidth <= bar.clientWidth")
    title = head.locator(".note-title")
    expect(title).to_have_attribute("title", LONG)
    assert title.evaluate(FIRST_WORD_SHOWN)
    assert title.evaluate("(title) => title.scrollWidth > title.clientWidth")

    title.click()
    assert title.evaluate(
        "(title) => title.scrollWidth <= title.clientWidth"
        " && title.scrollHeight <= title.clientHeight"
    )
    assert bar.evaluate("(bar) => bar.scrollWidth <= bar.clientWidth")
    title.click()
    assert bar.evaluate(one_line)

    beside.click()
    expect(page.locator("#title")).to_have_text("Planner")
    expect(page.locator("#note .note-title")).to_have_text(LONG)
    assert opened.console == []
    opened.close()


def test_the_search_filters_by_title_and_holder_as_typed_and_escape_clears_it(
    opened: Opened, kernel: Served, local: FakePlace
) -> None:
    page = opened.page
    written(kernel, local, "Login plan", "Planner")
    written(kernel, local, "Review notes", "Reviewer")
    written(kernel, local, "Observations", "Observer")
    notes(page)
    search = page.get_by_role("searchbox", name="Search notes")
    expect(search).to_be_focused()

    search.press_sequentially("plan")
    expect(titles(page)).to_have_text(["Login plan"])
    search.fill("REVIEWER")
    expect(titles(page)).to_have_text(["Review notes"])
    search.fill("nothing like it")
    expect(page.locator(".note-rows")).to_have_text("No note matches.")
    search.press("Escape")
    expect(search).to_have_value("")
    expect(titles(page)).to_have_text(["Observations", "Review notes", "Login plan"])


def test_new_note_in_the_lists_head_starts_a_note_no_session_holds(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    notes(page)
    page.get_by_role("region", name="Every note").get_by_role("button", name="New note").click()
    dialog = page.get_by_role("dialog", name="New note")
    expect(dialog).to_have_accessible_description(
        "The note is yours; attach it to a session when its agent should read it."
    )
    dialog.get_by_role("textbox", name="Title").fill("Ideas")
    page.keyboard.press("Enter")
    expect(page.frame_locator(".note-page iframe").locator("h1")).to_have_text("Ideas")
    expect(row(page, "Ideas")).to_have_attribute("aria-current", "true")
    expect(page.locator(".note-page .note-holders")).to_have_text("No session holds this note")
    (note,) = kernel.call("kernel.notes.list")["notes"]
    assert (note["title"], note["holders"], note["person"]) == ("Ideas", [], True)


def test_a_rows_menu_and_a_right_click_open_attach_rename_and_delete(
    opened: Opened, kernel: Served, local: FakePlace
) -> None:
    page = opened.page
    plan = written(kernel, local, "Login plan", "Planner")
    notes(page)

    row(page, "Login plan").click(button="right")
    menu = page.get_by_role("menu", name="Actions for Login plan")
    expect(menu.locator(".menu-label")).to_have_text(
        ["Open beside Planner", "Attach to a session", "Move to a group", "Rename", "Delete…"]
    )
    menu.get_by_role("menuitem", name="Attach to a session").click()
    menu = page.get_by_role("menu", name="Attach to a session")
    expect(menu.locator(".menu-label")).to_have_text(["Back", "Reviewer", "Observer"])
    menu.get_by_role("menuitem", name="Observer").click()
    expect(menu).to_be_hidden()
    expect(row(page, "Login plan").locator(".note-row-main")).to_have_accessible_name(
        re.compile("Held by Planner, Observer$")
    )

    more = row(page, "Login plan").get_by_role("button", name="More actions for Login plan")
    expect(more).to_be_hidden()
    row(page, "Login plan").hover()
    expect(row(page, "Login plan").locator(".note-row-when")).to_be_hidden()
    more.click()
    page.get_by_role("menuitem", name="Rename").click()
    field = page.get_by_role("textbox", name="New title for Login plan")
    field.fill("Sign-in plan")
    field.press("Enter")
    expect(titles(page)).to_have_text(["Sign-in plan"])
    assert kernel.call("kernel.notes.get", {"id": plan["id"]})["title"] == "Sign-in plan"

    row(page, "Sign-in plan").click(button="right")
    page.get_by_role("menuitem", name="Delete…").click()
    dialog = page.get_by_role("dialog", name="Delete “Sign-in plan”?")
    expect(dialog).to_contain_text("2 sessions hold this note.")
    dialog.get_by_role("button", name="Delete note").click()
    expect(page.locator(".note-rows")).to_contain_text("No notes yet.")
    assert kernel.call("kernel.notes.list")["notes"] == []


def test_groups_made_by_dragging_and_the_menu_fold_rename_move_and_go_alike_on_two_pages(
    browser: Browser, opened: Opened, kernel: Served, local: FakePlace
) -> None:
    page = opened.page
    for title in ("Login plan", "Review notes", "Observations", "Draft"):
        written(kernel, local, title, "Planner")
    other = Opened(browser.new_context(color_scheme="dark"), kernel.address)
    try:
        notes(page)
        notes(other.page)
        row(page, "Login plan").click(button="right")
        page.get_by_role("menuitem", name="Move to a group").click()
        page.get_by_role("menuitem", name="New group…").click()
        name = page.get_by_role("textbox", name="Name of the new group")
        name.fill("Work")
        name.press("Enter")
        for each in (page, other.page):
            expect(each.locator(".note-group-name")).to_have_text(["Work"], timeout=SECOND)
            expect(each.locator(".note-group .note-row-title")).to_have_text(["Login plan"])

        row(page, "Review notes").drag_to(page.locator(".note-group-head", has_text="Work"))
        expect(other.page.locator(".note-group .note-row-title")).to_have_text(
            ["Review notes", "Login plan"], timeout=SECOND
        )
        row(page, "Draft").drag_to(row(page, "Observations"))
        name = page.get_by_role("textbox", name="Name of the new group")
        name.fill("Later")
        name.press("Enter")
        expect(other.page.locator(".note-group-name")).to_have_text(
            ["Later", "Work"], timeout=SECOND
        )
        expect(other.page.locator("[data-group] .note-row-title")).to_have_text(
            ["Draft", "Observations", "Review notes", "Login plan"]
        )

        page.get_by_role("button", name="Fold Work").click()
        expect(other.page.get_by_role("button", name="Unfold Work")).to_have_attribute(
            "aria-expanded", "false", timeout=SECOND
        )
        expect(other.page.locator("[data-group] .note-row-title")).to_have_text(
            ["Draft", "Observations"]
        )
        page.locator(".note-group-name", has_text="Work").dblclick()
        name = page.get_by_role("textbox", name="New name for Work")
        name.fill("Do")
        kernel.call("kernel.notes.create", {"title": "Interruption", "content": "<p>x</p>"})
        expect(row(page, "Interruption")).to_be_visible()
        name.press_sequentially("ne")
        name.press("Enter")
        page.locator(".note-group-head", has_text="Done").drag_to(
            page.locator(".note-group-head", has_text="Later"), target_position={"x": 10, "y": 2}
        )
        expect(other.page.locator(".note-group-name")).to_have_text(
            ["Done", "Later"], timeout=SECOND
        )
        page.get_by_role("button", name="Unfold Done").press("Alt+ArrowDown")
        expect(other.page.locator(".note-group-name")).to_have_text(
            ["Later", "Done"], timeout=SECOND
        )

        page.locator(".note-group-head", has_text="Later").click(button="right")
        page.get_by_role("menuitem", name="Ungroup; its notes stay").click()
        expect(other.page.locator(".note-group-name")).to_have_text(["Done"], timeout=SECOND)
        expect(other.page.locator(".note-rows > .note-row .note-row-title")).to_have_text(
            ["Interruption", "Draft", "Observations"]
        )
        arranged = kernel.call("kernel.noteGroups.list")
        assert [(g["name"], g["open"], len(g["notes"])) for g in arranged["groups"]] == [
            ("Done", False, 2)
        ]
    finally:
        other.close()


def test_the_list_and_its_menu_are_drawn_in_the_light_and_the_dark_theme(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    written(kernel, local, "Login plan", "Planner")
    colours = {}
    for scheme in ("light", "dark"):
        shown = Opened(browser.new_context(color_scheme=scheme), kernel.address)
        try:
            page = shown.page
            notes(page)
            row(page, "Login plan").click(button="right")
            menu = page.get_by_role("menu")
            expect(menu).to_be_visible()
            colours[scheme] = menu.evaluate(
                "(menu) => [getComputedStyle(menu).backgroundColor,"
                " getComputedStyle(document.querySelector('.note-row-title')).color]"
            )
            assert shown.console == []
        finally:
            shown.close()
    assert colours["light"][0] != colours["dark"][0]
    assert colours["light"][1] != colours["dark"][1]
    assert re.fullmatch(r"rgb\(255, 255, 255\)", colours["light"][0])

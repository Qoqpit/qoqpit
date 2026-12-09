"""The person's order of the sessions and their groups in a browser against a kernel with
the fake harness: sessions dragged into groups, between their members and out, with the
landing marked before the drop, a long list that scrolls while dragging, Alt+↑ and Alt+↓ and
the menu key on a focused row, the menus of a row, a group and the list, a group folded,
renamed, starting a session in itself and dissolved, a plain terminal among the sessions,
the place keys following the list, the same on two pages and in the light and the dark
theme."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, place
from tests.page import Opened, Served, choose_agent, served, unfold_advanced
from tests.sessions import create

SECOND = 1000
NAMES = ("Planner", "Reviewer", "Observer", "Writer")
MARKS = "#sessions.drop-below, #sessions .drop-into, #sessions .drop-above, #sessions .drop-below"


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def kernel(tmp_path: Path, local: FakePlace) -> Iterator[Served]:
    async def prepare(kernel: Kernel) -> None:
        for name in NAMES:
            await create(kernel, place="local", name=name)

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def ids(kernel: Served) -> dict[str, str]:
    """The sessions' and plain terminals' ids by their names."""
    sessions = kernel.call("kernel.sessions.list")["sessions"]
    terminals = kernel.call("kernel.plainTerminals.list")["terminals"]
    return {each["name"]: each["id"] for each in [*sessions, *terminals]}


def arranged(kernel: Served) -> list[Any]:
    """The kernel's list by the sessions' names: a name, or a group's name and its members."""
    names = {id: name for name, id in ids(kernel).items()}
    return [
        (unit["group"]["name"], [names[each] for each in unit["group"]["sessions"]])
        if unit["group"]
        else names[unit["session"]]
        for unit in kernel.call("kernel.sessionGroups.list")["units"]
    ]


def names(page: Page) -> Locator:
    return page.locator("#sessions .row-name")


def grouped(page: Page) -> Locator:
    return page.locator(".session-group .row-name")


def heads(page: Page) -> Locator:
    return page.locator(".session-group-name")


def head(page: Page, name: str) -> Locator:
    return page.locator(".session-group-head", has_text=name)


def row(page: Page, name: str) -> Locator:
    return page.locator("#sessions .row", has_text=name)


def labels(page: Page, name: str) -> Locator:
    return page.get_by_role("menu", name=name).locator(".menu-label")


def hover_at(page: Page, x: float, y: float, steps: int = 1) -> None:
    """Move a drag there and stay: Chromium tells the element entered of the drag only at
    the next move, which a pointer that rests makes by itself."""
    page.mouse.move(x, y, steps=steps)
    page.mouse.move(x, y)


def drag(page: Page, source: Locator, target: Locator, at: float, marked: Locator | None) -> None:
    """Drag `source` to `at` of `target`'s height, where `marked` (or nothing, without it)
    shows the landing before the drop."""
    start = source.bounding_box()
    end = target.bounding_box()
    assert start is not None
    assert end is not None
    page.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
    page.mouse.down()
    hover_at(page, end["x"] + end["width"] / 2, end["y"] + end["height"] * at, steps=8)
    if marked is None:
        expect(page.locator(MARKS)).to_have_count(0)
    else:
        expect(marked).to_have_class(re.compile(r"\bdrop-(into|above|below)\b"))
        expect(page.locator(MARKS)).to_have_count(1)
    page.mouse.up()


def name_group(page: Page, name: str) -> None:
    field = page.get_by_role("textbox", name="Name of the new group")
    expect(field).to_be_focused()
    field.fill(name)
    field.press("Enter")


def test_sessions_are_dragged_into_groups_between_members_and_out_alike_on_two_pages(
    browser: Browser, opened: Opened, kernel: Served
) -> None:
    page = opened.page
    other = Opened(browser.new_context(color_scheme="dark"), kernel.address)
    try:
        expect(names(page)).to_have_text(list(NAMES))
        drag(page, row(page, "Observer"), row(page, "Planner"), 0.5, row(page, "Planner"))
        name_group(page, "Work")
        for each in (page, other.page):
            expect(heads(each)).to_have_text(["Work"], timeout=SECOND)
            expect(grouped(each)).to_have_text(["Planner", "Observer"])
            expect(names(each)).to_have_text(["Planner", "Observer", "Reviewer", "Writer"])
        expect(head(page, "Work").locator(".count")).to_have_text("2")

        drag(page, row(page, "Writer"), head(page, "Work"), 0.7, head(page, "Work"))
        expect(grouped(other.page)).to_have_text(["Planner", "Observer", "Writer"], timeout=SECOND)
        drag(page, row(page, "Planner"), row(page, "Reviewer"), 0.1, row(page, "Reviewer"))
        expect(names(other.page)).to_have_text(
            ["Observer", "Writer", "Planner", "Reviewer"], timeout=SECOND
        )
        expect(grouped(other.page)).to_have_text(["Observer", "Writer"])

        before = kernel.call("kernel.sessionGroups.list")
        drag(page, row(page, "Planner"), row(page, "Reviewer"), 0.1, None)
        expect(names(page)).to_have_text(["Observer", "Writer", "Planner", "Reviewer"])
        assert kernel.call("kernel.sessionGroups.list") == before

        drag(page, row(page, "Writer"), page.locator("#sessions"), 0.9, page.locator("#sessions"))
        expect(names(other.page)).to_have_text(
            ["Observer", "Planner", "Reviewer", "Writer"], timeout=SECOND
        )
        drag(page, row(page, "Reviewer"), row(page, "Observer"), 0.9, row(page, "Observer"))
        expect(grouped(other.page)).to_have_text(["Observer", "Reviewer"], timeout=SECOND)
        assert arranged(kernel) == [("Work", ["Observer", "Reviewer"]), "Planner", "Writer"]

        drag(page, head(page, "Work"), row(page, "Writer"), 0.9, row(page, "Writer"))
        expect(names(other.page)).to_have_text(
            ["Planner", "Writer", "Observer", "Reviewer"], timeout=SECOND
        )
        assert arranged(kernel) == ["Planner", "Writer", ("Work", ["Observer", "Reviewer"])]
    finally:
        other.close()


def test_a_long_list_scrolls_while_a_session_is_dragged_near_its_edge(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    for at in range(24):
        kernel.call(
            "kernel.sessions.create",
            {"harness": "fake", "place": "local", "folder": "/work", "name": f"Extra {at:02}"},
        )
    page.set_viewport_size({"width": 1280, "height": 480})
    expect(names(page)).to_have_count(28)
    rows = page.locator("#sessions")
    box = rows.bounding_box()
    start = row(page, "Planner").bounding_box()
    assert box is not None
    assert start is not None
    x = start["x"] + start["width"] / 2
    page.mouse.move(x, start["y"] + start["height"] / 2)
    page.mouse.down()
    for step in range(40):
        page.mouse.move(x, box["y"] + box["height"] - 8 - step % 2)
    assert rows.evaluate("(rows) => rows.scrollTop") > 0
    middle = box["y"] + box["height"] / 2
    page.mouse.move(x, middle)
    under = page.evaluate(
        "([x, y]) => document.elementFromPoint(x, y).closest('.row').dataset.id", [x, middle]
    )
    target = page.locator(f'#sessions .row[data-id="{under}"]')
    drag_box = target.bounding_box()
    assert drag_box is not None
    hover_at(page, x, drag_box["y"] + drag_box["height"] * 0.1, steps=4)
    expect(target).to_have_class(re.compile(r"\bdrop-above\b"))
    page.mouse.up()
    expect(names(page).first).to_have_text("Reviewer")
    order = arranged(kernel)
    named = {id: name for name, id in ids(kernel).items()}
    assert order[order.index("Planner") + 1] == named[under]


def test_the_keyboard_moves_a_focused_row_or_group_and_opens_its_menu(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    reviewer = row(page, "Reviewer").locator(".row-main")
    reviewer.focus()
    reviewer.press("Alt+ArrowUp")
    expect(names(page)).to_have_text(["Reviewer", "Planner", "Observer", "Writer"])
    expect(row(page, "Reviewer").locator(".row-main")).to_be_focused()
    reviewer.press("Alt+ArrowUp")
    reviewer.press("Alt+ArrowDown")
    expect(names(page)).to_have_text(["Planner", "Reviewer", "Observer", "Writer"])
    reviewer.press("Alt+ArrowDown")
    expect(names(page)).to_have_text(["Planner", "Observer", "Reviewer", "Writer"])
    expect(row(page, "Reviewer").locator(".row-main")).to_be_focused()

    reviewer.press("Shift+F10")
    expect(labels(page, "Actions for Reviewer")).to_have_text(
        [
            "Rename",
            "Open in a new window",
            "Sleep",
            "Move to a group",
            "Move up",
            "Move down",
            "Show files",
            "Copy session ID",
            "End…",
        ]
    )
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_be_hidden()

    found = ids(kernel)
    params = {"name": "Work", "sessions": [found["Writer"]], "before": found["Planner"]}
    kernel.call("kernel.sessionGroups.create", params)
    fold = page.get_by_role("button", name="Fold Work")
    fold.focus()
    fold.press("Alt+ArrowDown")
    expect(heads(page)).to_have_count(1)
    expect(page.locator("#sessions > *").nth(1)).to_have_attribute("data-group", re.compile("."))
    expect(page.get_by_role("button", name="Fold Work")).to_be_focused()
    assert arranged(kernel) == ["Planner", ("Work", ["Writer"]), "Observer", "Reviewer"]
    page.get_by_role("button", name="Fold Work").press("ContextMenu")
    expect(labels(page, "Actions for Work")).to_have_text(
        [
            "New session in this group",
            "Rename",
            "Move up",
            "Move down",
            "New group",
            "Ungroup; its sessions stay",
        ]
    )


def in_the_empty_list(page: Page) -> None:
    """A right click on the list below its last row."""
    rows = page.locator("#sessions")
    box = rows.bounding_box()
    assert box is not None
    rows.click(button="right", position={"x": 40, "y": box["height"] - 12})


def test_a_rows_menu_moves_the_session_into_a_group_and_out_renames_and_ends_it(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    row(page, "Reviewer").click(button="right")
    expect(labels(page, "Actions for Reviewer")).to_have_text(
        [
            "Rename",
            "Open in a new window",
            "Sleep",
            "Move to a group",
            "Move up",
            "Move down",
            "Show files",
            "Copy session ID",
            "End…",
        ]
    )
    page.get_by_role("menuitem", name="Move to a group").click()
    expect(labels(page, "Move to a group")).to_have_text(["Back", "New group…"])
    page.get_by_role("menuitem", name="New group…").click()
    name_group(page, "Work")
    expect(heads(page)).to_have_text(["Work"])
    assert arranged(kernel) == ["Planner", ("Work", ["Reviewer"]), "Observer", "Writer"]

    row(page, "Writer").click(button="right")
    page.get_by_role("menuitem", name="Move to a group").click()
    expect(labels(page, "Move to a group")).to_have_text(["Back", "Work", "New group…"])
    page.get_by_role("menuitem", name="Work").click()
    expect(grouped(page)).to_have_text(["Reviewer", "Writer"])
    row(page, "Writer").click(button="right")
    page.get_by_role("menuitem", name="Move to a group").click()
    expect(page.get_by_role("menuitemradio", name="Work")).to_have_attribute("aria-checked", "true")
    page.get_by_role("menuitem", name="No group").click()
    expect(grouped(page)).to_have_text(["Reviewer"])
    assert arranged(kernel) == ["Planner", ("Work", ["Reviewer"]), "Writer", "Observer"]

    row(page, "Planner").click(button="right")
    page.get_by_role("menuitem", name="Rename").click()
    field = page.get_by_role("textbox", name="New name for Planner")
    field.fill("Lead")
    field.press("Enter")
    expect(names(page).first).to_have_text("Lead")
    row(page, "Lead").click(button="right")
    page.get_by_role("menuitem", name="End…").click()
    expect(page.get_by_role("dialog", name="End “Lead”?")).to_be_visible()
    page.keyboard.press("Escape")


def test_the_menus_of_a_group_and_of_the_list_reach_their_actions(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    found = ids(kernel)
    params = {"name": "Work", "sessions": [found["Reviewer"]], "before": found["Observer"]}
    kernel.call("kernel.sessionGroups.create", params)
    head(page, "Work").click(button="right")
    page.get_by_role("menuitem", name="Move up").click()
    expect(page.locator("#sessions > *").first).to_have_attribute("data-group", re.compile("."))
    assert arranged(kernel) == [("Work", ["Reviewer"]), "Planner", "Observer", "Writer"]

    in_the_empty_list(page)
    expect(labels(page, "Sessions")).to_have_text(["New session", "New group"])
    page.get_by_role("menuitem", name="New group").click()
    page.get_by_role("textbox", name="Name of the new group").press("Escape")
    expect(heads(page)).to_have_text(["Work"])
    in_the_empty_list(page)
    page.get_by_role("menuitem", name="New group").click()
    name_group(page, "Empty")
    expect(heads(page)).to_have_text(["Empty", "Work"])
    expect(page.locator(".session-group").first.locator(".empty")).to_have_text(
        "No sessions. Drag one here."
    )
    in_the_empty_list(page)
    page.get_by_role("menuitem", name="New session").click()
    expect(page.locator("#create-dialog")).to_be_visible()
    expect(page.locator("#create-dialog .start-group")).to_be_hidden()


def test_a_group_folds_to_its_most_urgent_state_is_renamed_starts_a_session_and_dissolves(
    opened: Opened, kernel: Served, tmp_path: Path
) -> None:
    page = opened.page
    found = ids(kernel)
    params = {"name": "Work", "sessions": [found["Planner"], found["Observer"]]}
    kernel.call("kernel.sessionGroups.create", params)
    kernel.call("kernel.sessions.end", {"id": found["Observer"]})
    expect(row(page, "Observer")).to_have_class(re.compile(r"\bended\b"))
    expect(grouped(page)).to_have_text(["Planner", "Observer"])
    planner = row(page, "Planner").locator(".state")
    state = planner.get_attribute("data-state")
    label = planner.inner_text()
    assert state not in {None, "ended"}

    page.get_by_role("button", name="Fold Work").click()
    expect(grouped(page)).to_have_count(0)
    expect(head(page, "Work").locator(".group-state")).to_have_attribute("data-state", str(state))
    expect(head(page, "Work").locator(".visually-hidden")).to_have_text(label)
    expect(head(page, "Work").locator(".count")).to_have_text("2")
    assert arranged(kernel)[2] == ("Work", ["Planner", "Observer"])
    assert kernel.call("kernel.sessionGroups.list")["units"][2]["group"]["open"] is False
    page.get_by_role("button", name="Unfold Work").click()
    expect(grouped(page)).to_have_text(["Planner", "Observer"])
    expect(head(page, "Work").locator(".group-state")).to_have_count(0)

    page.locator(".session-group-name", has_text="Work").dblclick()
    field = page.get_by_role("textbox", name="New name for Work")
    field.fill("Done")
    field.press("Enter")
    expect(heads(page)).to_have_text(["Done"])

    head(page, "Done").hover()
    page.get_by_role("button", name="New session in Done").click()
    form = page.locator("#create-dialog")
    expect(form.locator(".start-group")).to_have_text("The session will join “Done”.")
    choose_agent(form, "fake")
    unfold_advanced(form).locator("select[name=place]").select_option("local")
    form.locator("input[name=folder]").fill(str(tmp_path))
    form.locator("input[name=name]").fill("Helper")
    form.get_by_role("button", name="Start session", exact=True).click()
    expect(grouped(page)).to_have_text(["Planner", "Observer", "Helper"])
    assert arranged(kernel) == ["Reviewer", "Writer", ("Done", ["Planner", "Observer", "Helper"])]
    page.locator("#new-session").click()
    expect(form.locator(".start-group")).to_be_hidden()
    form.get_by_role("button", name="Cancel").click()

    head(page, "Done").hover()
    page.get_by_role("button", name="Ungroup Done; its sessions stay").click()
    expect(heads(page)).to_have_count(0)
    expect(names(page)).to_have_text(["Reviewer", "Writer", "Planner", "Observer", "Helper"])
    assert arranged(kernel) == ["Reviewer", "Writer", "Planner", "Observer", "Helper"]


def test_a_plain_terminal_is_ordered_grouped_and_started_in_a_group_like_a_session(
    opened: Opened, kernel: Served, tmp_path: Path
) -> None:
    page = opened.page
    start = {"place": "local", "folder": str(tmp_path), "name": "Logs"}
    kernel.call("kernel.plainTerminals.start", start)
    expect(names(page)).to_have_text([*NAMES, "Logs"])
    found = ids(kernel)
    kernel.call("kernel.sessionGroups.create", {"name": "Work", "sessions": [found["Writer"]]})
    expect(heads(page)).to_have_text(["Work"])

    drag(page, row(page, "Logs"), head(page, "Work"), 0.7, head(page, "Work"))
    expect(grouped(page)).to_have_text(["Writer", "Logs"])
    row(page, "Logs").click(button="right")
    expect(labels(page, "Actions for Logs")).to_have_text(
        [
            "Rename",
            "Open in a new window",
            "Move to a group",
            "Move up",
            "Copy session ID",
            "End…",
        ]
    )
    page.get_by_role("menuitem", name="End…").click()
    dialog = page.get_by_role("dialog", name="End “Logs”?")
    expect(dialog.get_by_role("button", name="End terminal")).to_be_visible()
    dialog.get_by_role("button", name="Cancel").click()

    head(page, "Work").hover()
    page.get_by_role("button", name="New session in Work").click()
    form = page.locator("#create-dialog")
    form.get_by_role("radio", name="Plain terminal").check()
    unfold_advanced(form).locator("select[name=place]").select_option("local")
    form.locator("input[name=folder]").fill(str(tmp_path))
    form.locator("input[name=name]").fill("Shell")
    form.get_by_role("button", name="Start session", exact=True).click()
    expect(grouped(page)).to_have_text(["Writer", "Logs", "Shell"])
    assert arranged(kernel)[-1] == ("Work", ["Writer", "Logs", "Shell"])


def test_the_place_keys_follow_the_list_as_arranged_and_skip_a_folded_group(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    found = ids(kernel)
    members = [found["Writer"], found["Planner"]]
    params = {"name": "Work", "sessions": members, "before": found["Reviewer"]}
    kernel.call("kernel.sessionGroups.create", params)
    expect(names(page)).to_have_text(["Writer", "Planner", "Reviewer", "Observer"])
    numbers = page.locator(".row .place-key")
    expect(numbers).to_have_text(["1", "2", "3", "4"])
    page.keyboard.press("Control+Digit1")
    expect(page.locator("#title")).to_have_text("Writer")
    page.keyboard.press("Control+Digit3")
    expect(page.locator("#title")).to_have_text("Reviewer")

    page.get_by_role("button", name="Fold Work").click()
    expect(names(page)).to_have_text(["Reviewer", "Observer"])
    expect(numbers).to_have_text(["1", "2"])
    page.keyboard.press("Control+Digit2")
    expect(page.locator("#title")).to_have_text("Observer")


def test_the_groups_and_their_menu_are_drawn_in_the_light_and_the_dark_theme(
    browser: Browser, kernel: Served
) -> None:
    found = ids(kernel)
    kernel.call("kernel.sessionGroups.create", {"name": "Work", "sessions": [found["Writer"]]})
    colours = {}
    for scheme in ("light", "dark"):
        shown = Opened(browser.new_context(color_scheme=scheme), kernel.address)
        try:
            page = shown.page
            head(page, "Work").click(button="right")
            menu = page.get_by_role("menu", name="Actions for Work")
            expect(menu).to_be_visible()
            colours[scheme] = menu.evaluate(
                "(menu) => [getComputedStyle(menu).backgroundColor,"
                " getComputedStyle(document.querySelector('.session-group-name')).color]"
            )
            assert shown.console == []
        finally:
            shown.close()
    assert colours["light"][0] != colours["dark"][0]
    assert colours["light"][1] != colours["dark"][1]

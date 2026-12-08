"""The sidebar's rows, groups and tabs in a browser against a kernel with the fake harness:
every row is one line of 32 pixels, 44 on a telephone, with a dot, a mark, the name and at
its end a pill saying what a waiting session asks for or that it works, else the time; a
hovered row shows its actions in place of the pill, and on a telephone, where the sidebar is
a drawer, the row's menu holds them; a folded group is a tinted card that shows how many of
its sessions wait; and Sessions and Notes are tabs, the chosen one's count on the accent."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import Asks, AsksPermission, FakeHarness, Finishes, Takes
from tests.chat_script import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served

NEW = {"harness": "fake", "place": "fake", "folder": "/work"}
ENDS = {"Build checks": "Approve", "Docs refresh": "Answer", "Release notes": "Working"}


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


def create(kernel: Served, name: str) -> str:
    return str(kernel.call("kernel.sessions.create", {**NEW, "name": name})["id"])


def play(kernel: Served, id: str, *steps: Takes | Asks | AsksPermission | Finishes) -> None:
    async def work() -> None:
        kernel.harness.session(id).play(*steps)

    kernel.run(work)


@pytest.fixture
def sessions(kernel: Served) -> dict[str, str]:
    """A session waiting for permission, one for an answer, one working and one idle."""
    found = {name: create(kernel, name) for name in [*ENDS, "Fix login redirect"]}
    command = AsksPermission("bash", '{"command": "make"}', "c1", usage("r1"))
    play(kernel, found["Build checks"], Takes("Run the build"), command)
    play(kernel, found["Docs refresh"], Takes("Refresh the docs"), Asks("Which?", usage("r2")))
    play(kernel, found["Docs refresh"], Finishes())
    play(kernel, found["Release notes"], Takes("Write the release notes"))
    return found


def opened(browser: Browser, kernel: Served, width: int = 1200, height: int = 760) -> Opened:
    context = browser.new_context(viewport={"width": width, "height": height}, color_scheme="light")
    return Opened(context, kernel.address)


def heights(shown: Opened) -> list[float]:
    """The rows' heights, read in one go from the list as it is: rows found first and read
    after would be gone if the list was drawn again in between."""
    found: list[float] = shown.page.locator("#sessions").evaluate(
        "(list) => [...list.querySelectorAll('.row')].map((row) => row.offsetHeight)"
    )
    return found


@pytest.mark.usefixtures("sessions")
def test_a_row_is_one_line_ending_in_what_it_waits_for_or_its_time_and_hover_shows_actions(
    browser: Browser,
    kernel: Served,
) -> None:
    shown = opened(browser, kernel)
    for name, end in ENDS.items():
        expect(shown.row(name).locator(".pill")).to_have_text(end)
    expect(shown.row("Build checks").locator(".pill")).to_have_class(re.compile(r"\bwaiting\b"))
    expect(shown.row("Release notes").locator(".pill")).to_have_class(re.compile(r"\bworking\b"))
    expect(shown.row("Release notes").locator(".dot")).to_have_attribute("data-state", "working")
    idle = shown.row("Fix login redirect")
    expect(idle.locator(".row-meta")).to_have_text("now")
    expect(idle.locator(".pill")).to_have_count(0)
    assert heights(shown) == [32, 32, 32, 32]

    waiting = shown.row("Build checks")
    rename = waiting.get_by_role("button", name="Rename Build checks")
    expect(rename).to_be_hidden()
    waiting.hover()
    expect(rename).to_be_visible()
    expect(waiting.get_by_role("button", name="End Build checks")).to_be_visible()
    expect(waiting.locator(".pill")).to_be_hidden()
    expect(waiting.get_by_role("button", name="Actions for Build checks")).to_be_hidden()
    idle.locator(".row-main").click()
    expect(idle).to_have_attribute("aria-current", "true")
    expect(idle.locator(".row-meta")).to_be_hidden()
    shown.close()


@pytest.mark.usefixtures("sessions")
def test_on_a_telephone_the_sidebar_is_a_drawer_whose_rows_open_their_menu(
    browser: Browser,
    kernel: Served,
) -> None:
    shown = opened(browser, kernel, width=390, height=844)
    page = shown.page
    page.get_by_role("button", name="Show the sidebar").first.click()
    width = page.locator(".sidebar").evaluate("(node) => node.getBoundingClientRect().width")
    assert width == 320
    row = shown.row("Build checks")
    expect(row.locator(".pill")).to_be_visible()
    expect(shown.page.locator("#sessions .row")).to_have_count(4)
    assert heights(shown) == [44, 44, 44, 44]
    expect(row.get_by_role("button", name="Rename Build checks")).to_be_hidden()
    row.get_by_role("button", name="Actions for Build checks").click()
    menu = page.get_by_role("menu", name="Actions for Build checks")
    expect(menu.get_by_role("menuitem", name="Rename")).to_be_visible()
    expect(page.locator(".sidebar")).to_be_visible()
    shown.close()


def test_a_folded_group_is_a_card_that_shows_how_many_of_its_sessions_wait(
    browser: Browser, kernel: Served, sessions: dict[str, str]
) -> None:
    members = [sessions[name] for name in ENDS]
    group = kernel.call("kernel.sessionGroups.create", {"name": "Ops", "sessions": members})
    shown = opened(browser, kernel)
    page = shown.page
    card = page.locator(".session-group")
    expect(card).to_have_css("background-color", "rgba(95, 95, 95, 0.07)")
    head = card.locator(".session-group-head")
    expect(head.locator("svg.folder")).to_have_count(1)
    expect(head.locator(".group-state")).to_have_count(0)

    kernel.call("kernel.sessionGroups.change", {"id": group["id"], "open": False})
    expect(head.locator(".group-state")).to_have_attribute("data-state", "waiting")
    expect(head.locator(".group-state-count")).to_have_text("2")
    expect(head.locator(".visually-hidden")).to_have_text("2 sessions wait for you")
    expect(head.locator(".count")).to_have_text("3")
    shown.close()


@pytest.mark.usefixtures("sessions")
def test_sessions_and_notes_are_tabs_and_the_chosen_ones_count_is_on_the_accent(
    browser: Browser,
    kernel: Served,
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    tab = page.locator("#show-sessions")
    expect(tab).to_have_attribute("aria-current", "page")
    expect(tab.locator(".count")).to_have_text("4")
    expect(tab.locator(".count")).to_have_css("background-color", "rgb(11, 65, 205)")

    page.locator("#open-notes").click()
    expect(page.locator("#open-notes")).to_have_attribute("aria-current", "page")
    expect(tab).not_to_have_attribute("aria-current", "page")
    expect(page.locator("#sessions")).to_be_hidden()
    tab.click()
    expect(tab).to_have_attribute("aria-current", "page")
    expect(page.locator("#sessions")).to_be_visible()
    shown.close()

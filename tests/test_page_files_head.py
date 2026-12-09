"""The Files panel's head, Open a file… and rows in a browser: the cockpit's 44 pixel head
with Refresh, a menu with Properties and Close and no folder name inside the session's card,
Open a file… with its key finding a file by words of its path and opening it, the rows' 32
pixels and 14 pixel chevron, and an empty folder saying what shows there. The place runs the
kernel's program for files as a process, on a synthetic folder of the test's own."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Served, served
from tests.test_page_files import (
    SECOND,
    Scheme,
    choose,
    create,
    open_panel,
    opened_on,
    row,
    sample,
)
from tests.test_session_files import ProcessPlace


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return sample(tmp_path)


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness(), place=ProcessPlace()) as serving:
        yield serving


def height(locator: Locator) -> float:
    box = locator.bounding_box()
    assert box is not None
    return box["height"]


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_head_and_the_rows_have_the_cockpits_sizes_inside_the_card(
    browser: Browser, kernel: Served, work: Path, scheme: Scheme
) -> None:
    create(kernel, work)
    opened = opened_on(browser, kernel, scheme)
    page = opened.page
    choose(page)
    open_panel(page)
    files = page.locator("#files")
    card, panel, chat = (page.locator(name).bounding_box() for name in (".main", "#files", "#chat"))
    assert card is not None
    assert panel is not None
    assert chat is not None
    assert card["x"] < panel["x"]
    assert panel["x"] + panel["width"] <= card["x"] + card["width"]
    assert abs(chat["x"] + chat["width"] - panel["x"]) <= 2
    assert height(files.locator(".files-head")) == 44
    expect(files.locator(".files-head")).to_have_text("Files")
    tools = files.locator(".files-head button:visible")
    names = tools.evaluate_all("(buttons) => buttons.map((button) => button.ariaLabel)")
    assert names == ["Refresh", "More for the files panel", "Close the files panel"]
    search = files.get_by_role("combobox", name="Open a file of the session's folder")
    expect(search).to_have_attribute("placeholder", "Open a file…")
    expect(search).to_have_attribute("title", "Open a file (Alt+Q)")
    expect(files.locator(".files-search-key")).to_have_text("Alt+Q")
    assert height(row(page, "src")) == 32
    chevron = row(page, "src").locator(".files-chevron svg").bounding_box()
    assert chevron is not None
    assert chevron["width"] == chevron["height"] == 14
    assert opened.console == []
    opened.close()


def test_open_a_file_finds_a_file_by_its_key_opens_it_and_reads_again_on_refresh(
    browser: Browser, kernel: Served, work: Path
) -> None:
    create(kernel, work)
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    open_panel(page)
    files = page.locator("#files")
    search = files.get_by_role("combobox", name="Open a file of the session's folder")
    page.get_by_role("button", name="Close the files panel").click()
    expect(files).to_be_hidden()
    page.locator("#chat .chat-list").focus()
    page.keyboard.press("Alt+KeyQ")
    expect(files).to_be_visible()
    expect(search).to_be_focused()
    search.fill("deep")
    found = files.get_by_role("listbox", name="Files found").get_by_role("option")
    expect(found).to_have_text(["deep.txtsrc/nested"], timeout=5 * SECOND)
    page.keyboard.press("Enter")
    expect(files.locator(".file-text code")).to_have_text("deep\nline two\n")
    expect(row(page, "deep.txt")).to_have_attribute("aria-selected", "true")
    expect(search).to_have_value("")
    search.fill("nothing such")
    expect(files.locator(".files-found-note")).to_have_text("No file matches")
    page.keyboard.press("Escape")
    expect(search).to_have_value("")
    expect(files.get_by_role("listbox", name="Files found")).to_be_hidden()

    search.fill("build")
    expect(files.locator(".files-found-note")).to_have_text("No file matches")
    (work / "added.txt").write_text("new\n")
    files.get_by_role("button", name="Refresh").click()
    search.fill("added")
    expect(found).to_have_text(["added.txt"], timeout=5 * SECOND)
    found.first.click()
    expect(files.locator(".file-text code")).to_have_text("new\n")
    assert opened.console == []
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_an_empty_folder_says_what_shows_there(
    browser: Browser, kernel: Served, tmp_path: Path, scheme: Scheme
) -> None:
    empty = tmp_path / "fresh"
    empty.mkdir()
    holder = tmp_path / "holder"
    (holder / "docs").mkdir(parents=True)
    create(kernel, empty, "Fresh")
    create(kernel, holder, "Holder")
    opened = opened_on(browser, kernel, scheme)
    page = opened.page
    choose(page, "Fresh")
    page.get_by_role("button", name="Files", exact=True).click()
    blank = page.locator("#files .files-blank")
    expect(blank).to_have_text(
        "This folder is emptyFiles the agent creates in fresh show up here.", timeout=5 * SECOND
    )
    choose(page, "Holder")
    open_panel(page)
    expect(blank).to_have_count(0)
    row(page, "docs").click()
    expect(page.locator("#files .files-note.empty")).to_have_text("Empty folder")
    opened.close()

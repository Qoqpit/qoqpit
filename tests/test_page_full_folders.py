"""A session's folder as one full path in the page: the New session window says where a
relative folder starts, from the place's home folder, and the session keeps that path; the
Files panel of a session whose folder is not there says so once, with no Reading… under it,
and reads again only on Refresh. Screenshots go to the folder `QOQPIT_SHOTS` names."""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.session_files import FILES
from qoqpit.testing.fake_harness import STARTING, FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served, unfold_advanced
from tests.page_modules import modules, run
from tests.test_page_start_choices import fake_models_only
from tests.test_session_files import ProcessPlace

Scheme = Literal["light", "dark"]
PLAIN = ""
"""The folder's help while it says nothing: empty, and so not shown."""
MISSING = "The session's folder is not there."
POLL = 3000
"""How often the Files panel reads its folders again, in milliseconds (files-model.js)."""


@pytest.fixture
def place() -> ProcessPlace:
    return ProcessPlace()


@pytest.fixture
def kernel(tmp_path: Path, place: ProcessPlace) -> Iterator[Served]:
    harness = FakeHarness(capabilities=STARTING)
    with served(tmp_path / "data", free_port(), harness, place=place) as serving:
        yield serving


def opened(browser: Browser, kernel: Served, scheme: Scheme = "light", width: int = 1300) -> Opened:
    context = browser.new_context(viewport={"width": width, "height": 760}, color_scheme=scheme)
    context.route_web_socket("**/api/v1/ws", fake_models_only)
    return Opened(context, kernel.address)


def listings(place: ProcessPlace) -> int:
    return sum(1 for command, _ in place.runs if FILES in command and "list" in command)


def open_files(page: Page, name: str) -> None:
    page.locator(".row", has_text=name).locator(".row-main").click()
    expect(page.locator("#title")).to_have_text(name)
    page.get_by_role("button", name="Files", exact=True).click()
    expect(page.locator("#files")).to_be_visible()


def test_the_new_session_window_says_where_a_relative_folder_starts_and_keeps_that_path(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    choose_agent(dialog, "fake")
    unfold_advanced(dialog).get_by_label("Place").select_option("fake")
    folder, hint = dialog.get_by_label("Folder", exact=True), dialog.locator("#folder-help")
    expect(hint).to_have_text(PLAIN)
    folder.fill("~/proby")
    expect(hint).to_have_text("Starts in /fake/home/proby")
    folder.fill("/srv/work")
    expect(hint).to_have_text(PLAIN)
    folder.fill("proby")
    expect(hint).to_have_text("Starts in /fake/home/proby")
    dialog.get_by_label("Name").fill("Proby")
    dialog.get_by_role("button", name="Start session", exact=True).click()
    expect(page.locator("#title")).to_have_text("Proby")
    [session] = kernel.call("kernel.sessions.list")["sessions"]
    assert session["folder"] == "/fake/home/proby"
    shown.close()


def test_the_help_names_the_full_path_only_where_it_is_not_the_folder_sent(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const form = await import('/new-session-form.js');
            const cases = [['proby', '/h/proby'], [' /h/proby ', '/h/proby'], ['proby', null]];
            return cases.map(([typed, full]) => form.folderHelp(typed, full, 'plain'));
            """,
        )
    assert result == ["Starts in /h/proby", "plain", "plain"]


def test_a_missing_folder_is_said_once_and_read_again_only_on_refresh(
    browser: Browser, kernel: Served, place: ProcessPlace, tmp_path: Path
) -> None:
    gone = tmp_path / "gone"
    params = {"harness": "fake", "place": "fake", "folder": str(gone), "name": "Gone"}
    kernel.call("kernel.sessions.create", params)
    shown = opened(browser, kernel)
    page = shown.page
    open_files(page, "Gone")
    files = page.locator("#files")
    expect(files.locator(".files-error")).to_have_text([MISSING])
    expect(files.get_by_text("Reading…")).to_have_count(0)
    read = listings(place)
    page.wait_for_timeout(POLL * 2.5)
    assert listings(place) == read
    expect(files.locator(".files-error")).to_have_text([MISSING])
    expect(files.get_by_text("Reading…")).to_have_count(0)

    gone.mkdir()
    (gone / "plan.md").write_text("# Plan\n")
    files.get_by_role("button", name="Refresh").click()
    expect(files.locator(".files-row", has_text="plan.md")).to_be_visible()
    expect(files.locator(".files-error")).to_be_hidden()
    shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1300, 820])
def test_it_looks_right_in_both_themes_at_a_wide_and_a_narrow_width(
    browser: Browser, kernel: Served, tmp_path: Path, scheme: Scheme, width: int
) -> None:
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path / "shots")
    shots.mkdir(parents=True, exist_ok=True)
    size = "wide" if width > 900 else "narrow"
    params = {"harness": "fake", "place": "fake", "folder": str(tmp_path / "gone"), "name": "Gone"}
    kernel.call("kernel.sessions.create", params)
    shown = opened(browser, kernel, scheme, width)
    page = shown.page
    open_files(page, "Gone")
    expect(page.locator("#files .files-error")).to_have_text([MISSING])
    page.screenshot(path=shots / f"files-missing-{scheme}-{size}.png")
    page.reload()
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    choose_agent(dialog, "fake")
    unfold_advanced(dialog).get_by_label("Place").select_option("fake")
    dialog.get_by_label("Folder", exact=True).fill("proby")
    expect(dialog.locator("#folder-help")).to_have_text("Starts in /fake/home/proby")
    page.screenshot(path=shots / f"new-session-{scheme}-{size}.png")
    shown.close()

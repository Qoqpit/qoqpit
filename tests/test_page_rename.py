"""Renaming a session in place, in a browser against a kernel with the fake harness: from
its row and from its name in the header, live on every open page; leaving the field keeps
the name written, as Enter does."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules, run


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


def start(kernel: Served, name: str) -> str:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": name}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    return id


def name_of(kernel: Served, id: str) -> str:
    name: str = kernel.call("kernel.sessions.get", {"id": id})["name"]
    return name


def test_a_session_is_renamed_from_its_row_and_every_page_shows_the_new_name(
    browser: Browser, kernel: Served
) -> None:
    id = start(kernel, "Fix the login")
    first = Opened(browser.new_context(color_scheme="light"), kernel.address)
    second = Opened(browser.new_context(color_scheme="dark"), kernel.address)
    page = first.page
    second.row("Fix the login").locator(".row-main").click()
    second.page.evaluate("window.notReloaded = true")

    row = first.row("Fix the login")
    row.hover()
    row.get_by_role("button", name="Rename Fix the login").click()
    field = page.get_by_role("textbox", name="New name for Fix the login")
    expect(field).to_be_focused()
    expect(field).to_have_value("Fix the login")
    field.fill("Repair the sign-in page")
    field.press("Enter")

    for opened in (first, second):
        expect(opened.row("Repair the sign-in page")).to_be_visible()
        expect(opened.page.locator("input.rename")).to_have_count(0)
    expect(second.page.locator("#title")).to_have_text("Repair the sign-in page")
    assert second.page.evaluate("window.notReloaded") is True
    assert name_of(kernel, id) == "Repair the sign-in page"
    peers = kernel.call("kernel.messages.peers")["peers"]
    assert [peer["name"] for peer in peers] == ["Repair the sign-in page"]
    first.close()
    second.close()


def test_escape_leaves_the_name_and_an_empty_name_is_refused_in_the_row(
    browser: Browser, kernel: Served
) -> None:
    id = start(kernel, "Keep me")
    opened = Opened(browser.new_context(), kernel.address)
    page = opened.page
    row = opened.row("Keep me")
    row.hover()
    row.get_by_role("button", name="Rename Keep me").click()
    field = page.get_by_role("textbox", name="New name for Keep me")
    field.fill("Something else")
    field.press("Escape")
    expect(field).to_have_count(0)
    expect(row.locator(".row-name")).to_have_text("Keep me")

    row.get_by_role("button", name="Rename Keep me").click()
    field.fill("   ")
    field.press("Enter")
    expect(field).to_be_focused()
    expect(field).to_have_attribute("aria-invalid", "")
    expect(field).to_have_attribute("title", "A session needs a name")
    field.fill("Kept after all")
    expect(field).not_to_have_attribute("aria-invalid", "")
    field.press("Escape")
    assert name_of(kernel, id) == "Keep me"
    opened.close()


def test_the_field_outlasts_the_rows_being_drawn_again(browser: Browser, kernel: Served) -> None:
    id = start(kernel, "Steady")
    opened = Opened(browser.new_context(), kernel.address)
    page = opened.page
    row = opened.row("Steady")
    row.hover()
    row.get_by_role("button", name="Rename Steady").click()
    field = page.get_by_role("textbox", name="New name for Steady")
    field.press("End")
    field.type(" hand")
    start(kernel, "Another")
    expect(opened.row("Another")).to_be_visible()
    field.type("s")

    expect(field).to_be_focused()
    expect(field).to_have_value("Steady hands")
    field.press("Enter")
    expect(opened.row("Steady hands")).to_be_visible()
    assert name_of(kernel, id) == "Steady hands"
    opened.close()


def chosen(opened: Opened, name: str) -> Page:
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened.page


def test_a_session_is_renamed_from_its_name_in_the_header(browser: Browser, kernel: Served) -> None:
    id = start(kernel, "Draft the report")
    start(kernel, "Other work")
    opened = Opened(browser.new_context(), kernel.address)
    page = chosen(opened, "Draft the report")

    page.locator("#title").click()
    field = page.get_by_role("textbox", name="New name for Draft the report")
    expect(field).to_be_focused()
    expect(page.locator("#title")).to_be_hidden()
    field.fill("")
    field.press("Enter")
    expect(field).to_have_attribute("title", "A session needs a name")
    expect(field).to_have_attribute("placeholder", "A session needs a name")
    field.fill("Weekly report")
    field.press("Enter")

    expect(page.locator("#title")).to_have_text("Weekly report")
    expect(opened.row("Weekly report")).to_be_visible()
    assert name_of(kernel, id) == "Weekly report"

    page.locator("#title").focus()
    page.keyboard.press("Enter")
    field = page.get_by_role("textbox", name="New name for Weekly report")
    field.fill("Not kept")
    field.press("Escape")
    expect(page.locator("#title")).to_have_text("Weekly report")

    page.locator("#title").click()
    page.locator("input.rename").fill("Kept on leaving")
    opened.row("Other work").locator(".row-main").click()
    expect(page.locator("#title")).to_have_text("Other work")
    expect(page.locator("input.rename")).to_have_count(0)
    expect(opened.row("Kept on leaving")).to_be_visible()
    assert name_of(kernel, id) == "Kept on leaving"
    opened.close()


def test_a_rename_the_kernel_refuses_keeps_the_field_with_the_reason(
    browser: Browser, kernel: Served
) -> None:
    start(kernel, "Short")
    opened = Opened(browser.new_context(), kernel.address)
    page = chosen(opened, "Short")
    page.locator("#title").click()
    field = page.get_by_role("textbox", name="New name for Short")
    field.evaluate("(input) => { input.maxLength = 300; }")
    field.fill("x" * 201)
    field.press("Enter")

    expect(field).to_be_focused()
    expect(field).to_have_value("x" * 201)
    expect(field).to_have_attribute("title", "Invalid params")
    opened.close()


def test_a_rename_keeps_a_trimmed_name_and_ignores_an_unchanged_one(browser: Browser) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const { renaming } = await import('/session-name.js');
            return [
              renaming('  New name ', 'Old'),
              renaming('Old', 'Old'),
              renaming(' ', 'Old'),
            ];
            """,
        )

    assert result == [{"name": "New name"}, {"name": None}, {"refused": "A session needs a name"}]

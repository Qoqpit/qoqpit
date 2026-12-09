"""The session's head in a browser: its menu, opened as the person opens it, and its views'
button with their menu."""

import re

from playwright.sync_api import Locator, Page, expect


def head_menu(page: Page) -> Locator:
    """Open the menu at the end of the session's head and give it back."""
    page.locator("#session-menu").click()
    menu = page.get_by_role("menu", name=re.compile("^More for "))
    expect(menu).to_be_visible()
    return menu


def head_item(page: Page, name: str) -> None:
    """Choose the row named `name` in the head's menu."""
    head_menu(page).get_by_role("menuitem", name=re.compile(f"^{re.escape(name)}")).click()


def shown_view(page: Page) -> Locator:
    """The session's head's views button, which shows the view on show and opens their menu."""
    return page.locator("#views .view-button")


def expect_view(page: Page, name: str) -> None:
    """Expect the view `name` on show, as the head's views button names it."""
    expect(shown_view(page)).to_have_attribute("aria-label", f"View: {name}")


def view_menu(page: Page) -> Locator:
    """Open the views' menu under the head's views button, unless it is open, and give it
    back."""
    menu = page.locator(".menu.view-menu")
    if not menu.is_visible():
        shown_view(page).click()
    expect(menu).to_be_visible()
    return menu


def view_button(page: Page, name: str) -> Locator:
    """The row of the view `name` in the views' menu, which this opens; a click on it shows
    the view and closes the menu."""
    label = page.locator(".menu-label", has_text=re.compile(f"^{re.escape(name)}$"))
    return view_menu(page).locator(".menu-row", has=label)

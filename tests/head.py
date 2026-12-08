"""The session's head in a browser: its menu, opened as the person opens it, and its views."""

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


def view_button(page: Page, name: str) -> Locator:
    """The button of the view `name` in the session's head."""
    return page.locator("#views").get_by_role("button", name=name, exact=True)

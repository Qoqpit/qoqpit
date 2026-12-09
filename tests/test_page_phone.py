"""The page at a telephone's width, in a browser against a kernel with the fake harness: one
thing at a time, the list of sessions on the whole screen while nothing else is shown, one
session with its views one at a time and the rest in its menu, the head's button back to the
list and the list's back to the session; forms and Settings on the whole screen; no target
too small for a finger; and the page as an app with its name, icons and bars in both
themes."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, Page, ViewportSize, expect

from qoqpit.testing.fake_harness import Asks, FakeHarness, Finishes, Takes
from tests.chat_script import usage
from tests.head import head_menu, view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.sessions import IN_A_TERMINAL

Scheme = Literal["light", "dark"]
PHONE: ViewportSize = {"width": 390, "height": 844}
NEW = {"harness": "fake", "place": "fake", "folder": "/work"}
SMALLEST = 40
TARGETS = """() => {
    const shown = (node) => {
        const box = node.getBoundingClientRect();
        const style = getComputedStyle(node);
        return box.width > 0 && box.height > 0 && style.visibility !== 'hidden'
            && node.closest('[hidden], [inert]') === null
            && box.bottom > 0 && box.top < innerHeight;
    };
    const scope = document.querySelector('dialog:modal') ?? document;
    const targets = [...scope.querySelectorAll(
        'button, select, input:not([type=checkbox], [type=radio], [type=hidden]), textarea, '
        + '[role=menuitem], [role=menuitemradio], [role=switch], .row-main, .note-row-main, '
        + 'label.set-row, label.agent-card'
    )].filter(shown);
    const name = (node) => node.getAttribute('aria-label') || node.textContent.trim().slice(0, 30)
        || node.className || node.tagName;
    // A target's reach: its box and what its ::after adds around it (`--hit-slop`).
    const reach = (node) => {
        const box = node.getBoundingClientRect();
        const after = getComputedStyle(node, '::after');
        const absolute = after.position === 'absolute';
        const out = (side) => (absolute ? Math.max(0, -parseFloat(side) || 0) : 0);
        return {
            width: box.width + out(after.left) + out(after.right),
            height: box.height + out(after.top) + out(after.bottom),
        };
    };
    // A control's label works it too; one whose ::after covers its row makes the row its reach.
    const labelled = (node) => [...(node.labels ?? [])].map((label) => {
        const after = getComputedStyle(label, '::after');
        const row = after.position === 'absolute' ? label.offsetParent : null;
        return (row ?? label).getBoundingClientRect();
    });
    const least = (box) => Math.min(box.width, box.height);
    const widest = (node) => [reach(node), ...labelled(node)]
        .reduce((best, each) => (least(each) > least(best) ? each : best));
    return targets
        .map((node) => ({ name: name(node), box: widest(node) }))
        .filter(({ box }) => least(box) < SMALLEST - 0.5)
        .map(({ name, box }) => `${name}: ${Math.round(box.width)}x${Math.round(box.height)}`);
}""".replace("SMALLEST", str(SMALLEST))


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness(capabilities=IN_A_TERMINAL)) as serving:
        yield serving


def create(kernel: Served, name: str) -> str:
    return str(kernel.call("kernel.sessions.create", {**NEW, "name": name})["id"])


def opened(browser: Browser, kernel: Served, scheme: Scheme = "light") -> Opened:
    kernel.call("kernel.settings.set", {"key": "kernel.theme", "value": scheme})
    context = browser.new_context(viewport=PHONE, color_scheme=scheme, has_touch=True)
    return Opened(context, kernel.address)


def box(page: Page, selector: str) -> dict[str, float]:
    found: dict[str, float] = page.locator(selector).evaluate(
        "(node) => { const b = node.getBoundingClientRect();"
        " return { x: b.x, y: b.y, width: b.width, height: b.height }; }"
    )
    return found


def fit_for_a_finger(page: Page) -> None:
    """Every target in view, or in the dialog open over the page, reaches at least SMALLEST
    pixels each way."""
    small: list[str] = page.evaluate(TARGETS)
    assert small == [], "\n".join(small)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_list_takes_the_screen_until_a_session_is_chosen_and_each_leads_back_to_the_other(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    create(kernel, "Fix login redirect")
    create(kernel, "Release notes")
    shown = opened(browser, kernel, scheme)
    page = shown.page
    sidebar = page.locator(".sidebar")
    expect(sidebar).to_be_visible()
    expect(page.locator(".row")).to_have_count(2)
    assert box(page, ".sidebar") == {"x": 0, "y": 0, **PHONE}
    expect(page.locator(".side-top .sidebar-toggle")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(sidebar).to_be_visible()
    settings = box(page, "#open-settings")
    assert settings["y"] + settings["height"] <= PHONE["height"]

    shown.row("Release notes").locator(".row-main").click()
    expect(page.locator("#title")).to_have_text("Release notes")
    expect(sidebar).to_be_hidden()
    assert box(page, ".main")["width"] == PHONE["width"]
    page.get_by_role("button", name="Show the sidebar").click()
    expect(sidebar).to_be_visible()
    assert box(page, ".sidebar")["width"] == PHONE["width"]
    page.get_by_role("button", name="Hide the sidebar").click()
    expect(sidebar).to_be_hidden()
    expect(page.locator("#title")).to_have_text("Release notes")
    fit_for_a_finger(page)
    page.get_by_role("button", name="Show the sidebar").click()
    fit_for_a_finger(page)
    shown.close()


def test_a_session_shows_one_view_at_a_time_and_its_menu_holds_the_others_and_its_files(
    browser: Browser, kernel: Served
) -> None:
    id = create(kernel, "Release notes")

    async def work() -> None:
        kernel.harness.session(id).play(
            Takes("Is it ready?"), Asks("Include the export?", usage("r1")), Finishes()
        )

    kernel.run(work)
    shown = opened(browser, kernel)
    page = shown.page
    shown.row("Release notes").locator(".row-main").click()
    expect(page.locator("#workspace")).to_have_attribute("data-view", "chat")
    expect(page.locator("#chat")).to_be_visible()
    expect(page.locator("#terminal")).to_be_hidden()
    for hidden in ("#open-files", "#focus-mode", "#views", ".session-sleep"):
        expect(page.locator(f".bar {hidden}")).to_be_hidden()
    title = page.locator("#title")
    assert title.evaluate("(node) => node.scrollWidth <= node.clientWidth")
    fit_for_a_finger(page)

    menu = head_menu(page)
    expect(menu.get_by_role("menuitemradio")).to_have_text(["Chat"])
    expect(menu.get_by_role("menuitem", name="Chat and terminal")).to_have_count(0)
    expect(menu.get_by_role("menuitem", name="Show files")).to_be_visible()
    fit_for_a_finger(page)
    menu.get_by_role("menuitem", name="Terminal", exact=True).click()
    expect(page.locator("#workspace")).to_have_attribute("data-view", "terminal")
    expect(page.locator("#chat")).to_be_hidden()

    page.set_viewport_size({"width": 1200, "height": 760})
    view_button(page, "Chat and terminal").click()
    page.set_viewport_size(PHONE)
    expect(page.locator("#workspace")).to_have_attribute("data-view", "chat")
    shown.close()


def test_forms_and_settings_fill_the_screen_and_a_question_stays_a_card(
    browser: Browser, kernel: Served
) -> None:
    create(kernel, "Release notes")
    shown = opened(browser, kernel)
    page = shown.page
    page.locator("#new-session").click()
    expect(page.locator("#create-dialog")).to_be_visible()
    assert box(page, "#create-dialog") == {"x": 0, "y": 0, **PHONE}
    fit_for_a_finger(page)
    page.locator("#create-dialog .cancel").click()

    page.locator("#open-settings").click()
    assert box(page, "#settings") == {"x": 0, "y": 0, **PHONE}
    fit_for_a_finger(page)
    page.locator(".set-item[data-page=notifications]").click()
    expect(page.locator("#settings-page-title")).to_have_text("Notifications")
    expect(page.get_by_role("switch", name="Notify this device")).to_be_visible()
    fit_for_a_finger(page)
    page.get_by_role("button", name="Back to the list of settings").click()
    page.locator(".set-item[data-page=voice]").click()
    fit_for_a_finger(page)
    page.locator("#settings-close").click()

    shown.row("Release notes").locator(".row-main").click()
    head_menu(page).get_by_role("menuitem", name="End…").click()
    end = box(page, "#end-dialog")
    assert end["width"] < PHONE["width"]
    shown.close()


@pytest.mark.parametrize(("scheme", "bars"), [("light", "#f7f7f7"), ("dark", "#171717")])
def test_the_page_is_an_app_with_its_name_and_icon_and_bars_in_the_theme_shown(
    browser: Browser, kernel: Served, scheme: Scheme, bars: str
) -> None:
    shown = opened(browser, kernel, scheme)
    page = shown.page
    head: dict[str, Any] = page.evaluate(
        """() => ({
            manifest: document.querySelector('link[rel=manifest]').href,
            touch: document.querySelector('link[rel=apple-touch-icon]').href,
            title: document.querySelector('meta[name=apple-mobile-web-app-title]').content,
            capable: document.querySelector('meta[name=apple-mobile-web-app-capable]').content,
            bars: document.querySelector('meta[name=theme-color]').content,
        })"""
    )
    origin = kernel.address.rstrip("/")
    assert head == {
        "manifest": f"{origin}/manifest.webmanifest",
        "touch": f"{origin}/app-icon-180.png",
        "title": "Qoqpit",
        "capable": "yes",
        "bars": bars,
    }
    manifest = page.evaluate("fetch('manifest.webmanifest').then((answer) => answer.json())")
    assert (manifest["name"], manifest["display"]) == ("Qoqpit", "standalone")
    for icon in manifest["icons"]:
        size = page.evaluate(
            """(src) => new Promise((done) => {
                const picture = new Image();
                picture.onload = () => done([picture.naturalWidth, picture.naturalHeight]);
                picture.onerror = () => done(null);
                picture.src = src;
            })""",
            icon["src"],
        )
        assert size is not None, icon
    assert shown.console == []
    shown.close()

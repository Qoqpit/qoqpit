"""Settings → Default sessions opens each harness in the permission mode in which the agent may
do the most, until the person picks another, and offers no `Default` beside it; Copilot's
page there, the only one named so, switches its approval of requests, and the menu of a
session whose harness approves requests by itself leaves that session's requests to the
person."""

import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import STARTING, FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules, run
from tests.test_page import Scheme

assert STARTING.start is not None
PERMISSIVE = replace(STARTING, start=replace(STARTING.start, permission_default="auto"))


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness(capabilities=PERMISSIVE)) as serving:
        yield serving


def opened(browser: Browser, kernel: Served, scheme: Scheme = "light", width: int = 1200) -> Page:
    context = browser.new_context(
        color_scheme=scheme, viewport={"width": width, "height": 860 if width > 600 else 780}
    )
    return Opened(context, kernel.address).page


def defaults_page(page: Page) -> None:
    """Show the fake harness's page of Settings → Default sessions."""
    if not page.locator("#settings").is_visible():
        page.click("#open-settings")
    page.locator(".set-item", has_text="Fake").click()
    expect(page.locator("#settings-page-title")).to_have_text("Fake")


def test_a_harness_opens_in_its_most_permissive_mode_and_keeps_the_one_picked(
    browser: Browser, kernel: Served
) -> None:
    page = opened(browser, kernel)
    defaults_page(page)
    mode = page.get_by_role("region", name="Fake").get_by_label("Permission mode")

    expect(mode.locator("option")).to_have_text(["Ask", "Auto"])
    expect(mode).to_have_value("auto")
    expect(page.get_by_role("region", name="Fake").locator(".mode-note")).to_have_text(
        "Acts without asking."
    )
    (listed,) = (
        entry
        for entry in kernel.call("kernel.sessionDefaults.list")["harnesses"]
        if entry["harness"] == "fake"
    )
    assert listed["permissionMode"] == "auto"

    mode.select_option("ask")
    expect(page.locator("#settings-saved")).to_have_class("set-saved on")
    (kept,) = (
        entry
        for entry in kernel.call("kernel.sessionDefaults.list")["harnesses"]
        if entry["harness"] == "fake"
    )
    assert kept["permissionMode"] == "ask"


def test_the_copilot_page_switches_approving_its_requests(browser: Browser, kernel: Served) -> None:
    page = opened(browser, kernel)
    page.click("#open-settings")
    item = page.locator(".set-item", has_text="GitHub Copilot")
    expect(item).to_have_count(1)
    expect(page.locator(".set-group", has=item).locator(".set-group-label")).to_have_text(
        "Default sessions"
    )
    item.click()
    expect(page.get_by_role("region", name="GitHub Copilot")).to_be_visible()
    expect(page.locator(".set-section", has_text="Agent settings")).to_be_visible()
    row = page.locator('.set-row[data-key="copilot.approve"]')

    expect(row).to_contain_text("Approve requests by itself")
    expect(row.get_by_role("switch")).to_be_checked()
    expect(page.locator('.set-row[data-key="copilot.approveLeft"]')).to_have_count(0)
    row.get_by_role("switch").uncheck()
    expect(page.locator("#settings-saved")).to_have_class("set-saved on")
    assert kernel.call("kernel.settings.get", {"key": "copilot.approve"})["value"] is False


def test_a_session_s_menu_leaves_its_requests_to_the_person(browser: Browser) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const { SessionApprovals, leftSessions, switched } =
                await import('/session-approvals.js');
            const values = { 'agent-plugin.approve': true };
            values['agent-plugin.approveLeft'] = '["older"]';
            const written = [];
            const store = {
                get: (key) => (key in values ? { value: values[key] } : null),
                write: async (key, value) => { written.push([key, value]); return { key, value }; },
                put: (setting) => { values[setting.key] = setting.value; },
            };
            const harnesses = () => [{ id: 'agent', plugin: 'agent-plugin' }, { id: 'other' }];
            const approvals = new SessionApprovals({ store, harnesses });
            const session = { id: 'one', harness: 'agent' };
            const shown = (each) => approvals.items(each).map(
                ({ label, current, description }) => ({ label, current, description }));
            const before = shown(session);
            await approvals.items(session)[0].action();
            const after = shown(session);
            await approvals.items(session)[0].action();
            const again = shown(session);
            const other = shown({ id: 'two', harness: 'other' });
            values['agent-plugin.approve'] = false;
            return {
                before, after, again, other, written, off: shown(session),
                broken: leftSessions('{'), kept: switched(Array(500).fill('x'), 'new').length,
            };
            """,
        )

    on = {"label": "Approve requests by itself", "current": True, "description": None}
    assert result["before"] == [on]
    assert result["after"] == [{**on, "current": False, "description": "Its requests wait for you"}]
    assert result["again"] == [on]
    assert result["written"] == [
        ["agent-plugin.approveLeft", '["older","one"]'],
        ["agent-plugin.approveLeft", '["older"]'],
    ]
    assert result["other"] == result["off"] == []
    assert (result["broken"], result["kept"]) == ([], 500)


def test_a_declared_permission_default_is_chosen_without_a_default_choice(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const start = await import('/start-fields.js');
            const ask = { id: 'ask', name: 'Ask' };
            const all = { id: 'all', name: 'All', unattended: true };
            const harness = (permissionDefault) => ({ name: 'H', capabilities: { start: {
                efforts: [], compact: [], permissionModes: [ask, all], permissionDefault } } });
            return {
                declared: start.startChoices(harness('all'), null, {}).permissionMode,
                picked: start.startChoices(harness('all'), null, { permissionMode: 'ask' })
                    .permissionMode.chosen,
                none: start.startChoices(harness(null), null, {}).permissionMode,
            };
            """,
        )

    assert [choice["value"] for choice in result["declared"]["choices"]] == ["ask", "all"]
    assert result["declared"]["chosen"] == "all"
    assert result["picked"] == "ask"
    assert result["none"]["choices"][0]["value"] == ""
    assert result["none"]["chosen"] == ""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1200, 390])
def test_it_looks_right_in_both_themes_in_a_wide_and_a_narrow_window(
    browser: Browser, kernel: Served, scheme: Scheme, width: int, tmp_path: Path
) -> None:
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    page = opened(browser, kernel, scheme, width)
    defaults_page(page)
    expect(page.get_by_role("region", name="Fake").get_by_label("Permission mode")).to_have_value(
        "auto"
    )
    page.screenshot(path=shots / f"default-sessions-{scheme}-{width}.png")
    if width < 600:
        page.locator(".set-back").click()
    page.locator(".set-item", has_text="GitHub Copilot").click()
    expect(page.locator('.set-row[data-key="copilot.approve"]')).to_be_visible()
    page.screenshot(path=shots / f"copilot-approve-{scheme}-{width}.png")
    fits: bool = page.evaluate(
        "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )
    assert fits

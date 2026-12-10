"""The settings window's pages of cards in a browser: Places as one page whose places are
added as rows of their plugin, a plugin that failed shown under its row, and no control of a
row cut at 1080 by 800."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_settings_page import open_page, show, stored, with_plugin


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(with_plugin(tmp_path / "data"), free_port(), FakeHarness()) as serving:
        yield serving


def test_places_are_one_page_and_a_place_is_added_as_a_row_of_its_plugin(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel.address)
    page = opened.page
    page.click("#open-settings")
    page.click('.set-item[data-page="places"]')
    expect(page.locator("#settings-page-title")).to_have_text("Places")
    listed = kernel.call("kernel.terminals.list")["places"]
    rows = page.locator(".place-row")
    expect(rows.locator(".set-label")).to_have_text([place["name"] for place in listed])
    expect(page.locator("#settings-body").get_by_text("{")).to_have_count(0)
    expect(page.locator(".set-back")).to_be_hidden()
    repeated = rows.evaluate_all(
        "rows => rows.filter((row) => row.querySelector('.set-pill')?.textContent"
        " === row.querySelector('.set-label').textContent).length"
    )
    assert repeated == 0

    page.get_by_role("button", name="Add a place").click()
    choices = page.locator(".set-choices")
    if choices.is_visible():
        choices.get_by_role("button", name="SSH places").click()
    expect(page.locator("#settings-page-title")).to_have_text("SSH places")
    editor = page.locator('.set-list[data-key="ssh-place.hosts"] .set-editor')
    for name, value in [("name", "Build box"), ("id", "build-box"), ("host", "build-box")]:
        editor.locator(f'input[name="{name}"]').fill(value)
    editor.get_by_role("button", name="Add place").click()
    hosts = page.locator('.set-list[data-key="ssh-place.hosts"]')
    expect(hosts.locator(".set-entry .set-label")).to_have_text(["Build box"])
    hosts.get_by_role("button", name="Add a place").click()
    for name, value in [("name", "Other"), ("id", "build-box"), ("host", "other")]:
        editor.locator(f'input[name="{name}"]').fill(value)
    editor.get_by_role("button", name="Add place").click()
    expect(editor.locator(".set-error")).to_have_text("Another place has the ID build-box.")
    editor.locator('input[name="folder"]').press("Escape")
    expect(hosts.locator(".set-editor")).to_have_count(0)
    expect(page.locator("#settings")).to_be_visible()
    assert json.loads(str(stored(kernel, "ssh-place.hosts"))) == [
        {"name": "Build box", "id": "build-box", "host": "build-box"}
    ]
    opened.close()


def test_a_plugin_that_failed_marks_plugins_and_shows_why_under_its_row(
    browser: Browser, tmp_path: Path
) -> None:
    data = with_plugin(tmp_path / "data")
    broken = data / "plugins" / "broken"
    broken.mkdir()
    (broken / "plugin.toml").write_text(
        'id = "broken"\nname = "Broken"\nversion = "0.1.0"\napi = "v1"\n'
        'description = "Fails."\nmodule = "missing.py"\n'
    )
    with served(data, free_port(), FakeHarness()) as serving:
        opened = open_page(browser, serving.address)
        page = opened.page
        show(page, "Plugins")
        expect(page.locator('.set-item[data-page="plugins"] .warn')).to_be_visible()
        plugin = page.locator(".plugin[data-id=broken]")
        expect(plugin.locator(".plugin-state")).to_have_text("Failed to load")
        expect(plugin.locator(".set-problem-title")).to_have_text("The plugin failed to load.")
        every = page.locator(".plugin[data-id=every-setting]")
        expect(every.locator(".plugin-state")).to_have_count(0)
        every.get_by_role("button", name="Settings of Every setting").click()
        expect(page.locator("#settings-page-title")).to_have_text("Every setting")
        opened.close()


CUT = """() => {
    const box = (node) => node.getBoundingClientRect();
    const main = box(document.querySelector('.set-main'));
    return [...document.querySelectorAll('#settings-body .set-row')].flatMap((row) => {
        const card = box(row.closest('.set-card'));
        const controls = row.querySelectorAll('.set-ctl > *, .set-actions > *, .shortcut-keys > *');
        const shown = [...controls].filter((control) => control.getClientRects().length > 0);
        return shown.filter((control) => {
            const edge = box(control);
            const right = Math.min(card.right, main.right);
            return edge.right > right + 0.5 || edge.left < card.left - 0.5;
        }).map(() => row.dataset.key ?? row.textContent.trim().slice(0, 40));
    });
}"""


def test_at_1080_by_800_no_control_of_a_row_is_cut(browser: Browser, kernel: Served) -> None:
    opened = Opened(browser.new_context(viewport={"width": 1080, "height": 800}), kernel.address)
    page = opened.page
    page.click("#open-settings")
    pages = page.locator(".set-item").evaluate_all("(items) => items.map((i) => i.dataset.page)")
    for id in pages:
        page.click(f'.set-item[data-page="{id}"]')
        expect(page.locator("#settings-body .set-card").first).to_be_visible()
        expect(page.locator("#settings-body", has_text="Loading…")).to_have_count(0)
        assert page.evaluate(CUT) == [], id
    opened.close()


def test_a_place_is_removed_only_after_its_row_asks_and_never_while_sessions_are_there(
    browser: Browser, kernel: Served
) -> None:
    hosts = [{"name": "Build box", "id": "build-box", "host": "build-box"}]
    kernel.call("kernel.settings.set", {"key": "ssh-place.hosts", "value": json.dumps(hosts)})
    kernel.call("kernel.plugins.disable", {"id": "ssh-place"})
    kernel.call("kernel.plugins.enable", {"id": "ssh-place"})
    opened = open_page(browser, kernel.address)
    page = opened.page
    page.click("#open-settings")
    page.click('.set-item[data-page="places"]')
    place = page.locator('.place-row[data-id="ssh-build-box"]')
    remove = place.get_by_role("button", name="Remove Build box")
    remove.click()
    ask = place.get_by_role("group", name="Remove this place?")
    expect(ask).to_contain_text("Remove this place?")
    expect(remove).to_have_count(0)
    page.keyboard.press("Escape")
    expect(ask).to_have_count(0)
    expect(page.locator("#settings")).to_be_visible()
    expect(remove).to_be_focused()
    remove.click()
    ask.get_by_role("button", name="Cancel").click()
    expect(ask).to_have_count(0)
    assert json.loads(str(stored(kernel, "ssh-place.hosts"))) == hosts
    remove.click()
    ask.get_by_role("button", name="Remove", exact=True).click()
    expect(place).to_contain_text("Removed from its list.")
    expect(place.get_by_role("button", name="Edit Build box")).to_be_visible()
    assert json.loads(str(stored(kernel, "ssh-place.hosts"))) == []
    expect(page.locator("#toast")).to_be_hidden()

    drawn = page.evaluate(
        """async () => {
            const { PlacesPage } = await import('/places-page.js');
            const shown = new PlacesPage({ kernel: null, settings: { has: () => true } });
            const item = { setting: {}, index: 0, item: {} };
            const owner = { id: 'ssh-place', name: 'SSH places' };
            const row = (sessions) => shown.row({ id: 'ssh-a', name: 'A', owner, item,
                detail: 'Ready', reachable: true, sessions });
            return [1, 3].map((sessions) => {
                const node = row(sessions);
                return [node.querySelector('.place-busy').textContent,
                    node.querySelectorAll('[aria-label^="Remove"]').length];
            });
        }"""
    )
    assert drawn == [
        ["A session is here, so it cannot be removed until it ends.", 0],
        ["3 sessions are here, so it cannot be removed until they end.", 0],
    ]
    opened.close()


def test_the_open_fields_of_a_new_item_leave_no_empty_foot_under_the_list(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel.address)
    page = opened.page
    page.click("#open-settings")
    page.click('.set-item[data-page="ssh-place"]')
    hosts = page.locator('.set-list[data-key="ssh-place.hosts"]')
    foot = hosts.locator(".set-card-foot")
    expect(foot).to_be_visible()
    hosts.get_by_role("button", name="Add a place").click()
    expect(hosts.locator(".set-editor")).to_be_visible()
    expect(foot).to_be_hidden()
    hosts.get_by_role("button", name="Cancel").click()
    expect(foot).to_be_visible()
    opened.close()


def test_the_speed_of_reading_is_chosen_from_the_cockpits_list(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel.address)
    page = opened.page
    page.click("#open-settings")
    page.click('.set-item[data-page="voice"]')
    page.locator(".voice-more > summary").click()
    speed = page.locator('.set-row[data-key="kernel.voiceRate"]').get_by_role("combobox")
    times = "\N{MULTIPLICATION SIGN}"
    rates = ["0.8", "0.9", "1", "1.1", "1.25", "1.5", "1.75", "2"]
    expect(speed.locator("option")).to_have_text([rate + times for rate in rates])
    expect(speed.locator("option:checked")).to_have_text("1" + times)
    speed.select_option(label="1.5" + times)
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    assert stored(kernel, "kernel.voiceRate") == 1.5
    opened.close()

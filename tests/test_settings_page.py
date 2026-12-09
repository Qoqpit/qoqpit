"""The settings window in a browser against a kernel with a test plugin that declares one
setting of every type: each changed from the page, refused, reset, kept over a reload and a
restart, followed live from other clients, and the theme and text size applied."""

import json
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio
import pytest
from playwright.sync_api import Browser, Locator, Page, WebSocket, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness
from tests.copy_support import repository
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_page import SECOND, Scheme

PLUGIN = Path(__file__).parent / "plugins" / "every-setting"
PLACEHOLDER = "test-only-placeholder-secret-0000"
"""Not a real key: what the test stores as a secret and looks for in what the page got."""


def with_plugin(data: Path) -> Path:
    shutil.copytree(PLUGIN, data / "plugins" / PLUGIN.name)
    return data


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(with_plugin(tmp_path / "data"), free_port(), FakeHarness()) as serving:
        yield serving


def open_page(browser: Browser, address: str, scheme: Scheme = "light") -> Opened:
    return Opened(browser.new_context(color_scheme=scheme), address)


def show(page: Page, label: str) -> None:
    if not page.locator("#settings").is_visible():
        page.click("#open-settings")
    page.locator(".set-item", has_text=label).click()
    expect(page.locator("#settings-page-title")).to_have_text(label)


def row(page: Page, key: str) -> Locator:
    return page.locator(f'.set-row[data-key="{key}"]:not([data-typed])')


def stored(kernel: Served, key: str) -> object:
    return kernel.call("kernel.settings.get", {"key": key})["value"]


def test_backup_settings_show_the_result_of_automatic_copies(
    browser: Browser, tmp_path: Path
) -> None:
    def create_repository() -> Path:
        return anyio.run(repository, tmp_path)

    with ThreadPoolExecutor(max_workers=1) as setup:
        remote = setup.submit(create_repository).result()
    hook = remote / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o700)

    async def short_wait(kernel: Kernel) -> None:
        kernel.copies.delay = 0.1
        kernel.copies.retry = 0.1

    with served(tmp_path / "data", free_port(), FakeHarness(), short_wait) as serving:
        opened = open_page(browser, serving.address)
        try:
            page = opened.page
            show(page, "Backups")
            expect(page.get_by_text("Backup destination not set")).to_be_visible()
            repository_input = row(page, "git-copy.repository").get_by_role("textbox")
            repository_input.fill(str(remote))
            repository_input.press("Tab")
            expect(page.get_by_text("Git refused the copy", exact=False)).to_be_visible()
            hook.unlink()
            expect(page.get_by_text("Last successful copy", exact=True)).to_be_visible()
            expect(page.get_by_text("Omitted from the last copy", exact=True)).to_be_visible()
            expect(page.get_by_text("Git refused the copy", exact=False)).to_have_count(0)
        finally:
            opened.close()


def test_a_plugin_gets_a_page_with_a_working_control_for_every_type(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel.address)
    page = opened.page
    received: list[str] = []
    page.on("websocket", lambda socket: keep_frames(socket, received))
    page.reload()
    show(page, "Every setting")
    expect(page.locator(".set-row .set-label")).to_have_text(
        [
            "Notify when ready",
            "Tone",
            "Retries",
            "Volume",
            "Service key",
            "Compact rows",
            "Greeting",
        ]
    )
    expect(page.locator(".set-row", has_text="enabled")).to_have_count(0)

    row(page, "every-setting.notify").get_by_role("switch").check()
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    row(page, "every-setting.tone").get_by_role("radio", name="Brisk").click()
    row(page, "every-setting.retries").get_by_role("spinbutton").fill("7")
    row(page, "every-setting.retries").get_by_role("spinbutton").press("Enter")
    row(page, "every-setting.volume").get_by_role("spinbutton").fill("0.25")
    row(page, "every-setting.volume").get_by_role("spinbutton").press("Enter")
    row(page, "every-setting.greeting").get_by_role("textbox").fill("Good morning")
    row(page, "every-setting.greeting").get_by_role("textbox").press("Enter")
    secret = row(page, "every-setting.serviceKey")
    expect(secret.locator(".set-secret")).to_have_text("Not set")
    secret.get_by_role("button", name="Set", exact=True).click()
    secret.get_by_label("New Service key").fill(PLACEHOLDER)
    secret.get_by_role("button", name="Save").click()
    expect(secret.locator(".set-secret")).to_have_text("Set")
    row(page, "every-setting.compact").get_by_role("switch").check()

    expect(row(page, "every-setting.compact").locator(".set-scope")).to_have_text(
        "This device only"
    )
    expect(row(page, "every-setting.greeting").get_by_role("button", name="Reset")).to_be_visible()
    assert stored(kernel, "every-setting.notify") is True
    assert stored(kernel, "every-setting.tone") == "brisk"
    assert stored(kernel, "every-setting.retries") == 7
    assert stored(kernel, "every-setting.volume") == 0.25
    assert stored(kernel, "every-setting.greeting") == "Good morning"
    assert kernel.call("kernel.settings.get", {"key": "every-setting.serviceKey"})["isSet"]
    assert stored(kernel, "every-setting.compact") is False, "a device setting, kept per device"

    page.reload()
    show(page, "Every setting")
    expect(row(page, "every-setting.tone").get_by_role("radio", name="Brisk")).to_be_checked()
    expect(row(page, "every-setting.retries").get_by_role("spinbutton")).to_have_value("7")
    expect(row(page, "every-setting.compact").get_by_role("switch")).to_be_checked()
    expect(row(page, "every-setting.serviceKey").locator(".set-secret")).to_have_text("Set")
    assert PLACEHOLDER not in page.content()
    assert not any(PLACEHOLDER in frame for frame in received)

    row(page, "every-setting.greeting").get_by_role("button", name="Reset").click()
    expect(row(page, "every-setting.greeting").get_by_role("textbox")).to_have_value("Hello")
    row(page, "every-setting.serviceKey").get_by_role("button", name="Clear").click()
    expect(row(page, "every-setting.serviceKey").locator(".set-secret")).to_have_text("Not set")
    assert not kernel.call("kernel.settings.get", {"key": "every-setting.serviceKey"})["isSet"]
    opened.close()


def keep_frames(socket: WebSocket, received: list[str]) -> None:
    socket.on("framereceived", lambda frame: received.append(str(frame)))


def test_a_refused_value_says_why_under_its_row_and_the_stored_one_stays(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel.address)
    page = opened.page
    show(page, "Every setting")
    retries = row(page, "every-setting.retries")

    retries.get_by_role("spinbutton").fill("12")
    retries.get_by_role("spinbutton").press("Enter")

    expect(retries.locator(".set-error")).to_have_text("Input should be at most 10")
    expect(retries.get_by_role("spinbutton")).to_have_value("3")
    assert stored(kernel, "every-setting.retries") == 3
    retries.get_by_role("spinbutton").fill("")
    retries.get_by_role("spinbutton").press("Enter")
    expect(retries.locator(".set-error")).to_have_text("Input should be a valid integer")
    retries.get_by_role("spinbutton").fill("4")
    retries.get_by_role("spinbutton").press("Enter")
    expect(retries.locator(".set-error")).to_have_count(0)
    opened.close()


def test_a_change_by_another_client_shows_within_a_second_and_plugins_come_and_go(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel.address)
    page = opened.page
    show(page, "Every setting")
    page.evaluate("window.notReloaded = true")

    kernel.call("kernel.settings.set", {"key": "every-setting.greeting", "value": "From afar"})
    kernel.call("kernel.settings.set", {"key": "every-setting.serviceKey", "value": PLACEHOLDER})

    greeting = row(page, "every-setting.greeting").get_by_role("textbox")
    expect(greeting).to_have_value("From afar", timeout=SECOND)
    expect(row(page, "every-setting.serviceKey").locator(".set-secret")).to_have_text(
        "Set", timeout=SECOND
    )
    kernel.call("kernel.plugins.disable", {"id": "every-setting"})
    expect(page.locator(".set-item", has_text="Every setting")).to_have_count(0, timeout=SECOND)
    expect(page.locator("#settings-page-title")).to_have_text("General")
    kernel.call("kernel.plugins.enable", {"id": "every-setting"})
    expect(page.locator(".set-item", has_text="Every setting")).to_be_visible(timeout=SECOND)
    assert page.evaluate("window.notReloaded") is True
    opened.close()


def test_the_theme_changes_every_open_window_at_once(browser: Browser, kernel: Served) -> None:
    first, second = open_page(browser, kernel.address), open_page(browser, kernel.address)
    for opened in (first, second):
        expect(opened.page.locator("html")).to_have_attribute("data-theme", "light")
    show(first.page, "General")

    row(first.page, "kernel.theme").get_by_role("radio", name="Dark").click()

    for opened in (first, second):
        expect(opened.page.locator("html")).to_have_attribute("data-theme", "dark", timeout=SECOND)
    assert first.page.evaluate("getComputedStyle(document.body).backgroundColor") == (
        "rgb(30, 30, 30)"
    )
    second.page.reload()
    expect(second.page.locator("html")).to_have_attribute("data-theme", "dark")
    row(first.page, "kernel.theme").get_by_role("radio", name="As the system").click()
    expect(second.page.locator("html")).to_have_attribute("data-theme", "light", timeout=SECOND)
    first.close()
    second.close()


def test_the_text_size_belongs_to_this_device(browser: Browser, kernel: Served) -> None:
    here = open_page(browser, kernel.address)
    elsewhere = open_page(browser, kernel.address)
    body_size = "getComputedStyle(document.body).fontSize"
    show(here.page, "General")
    expect(row(here.page, "kernel.textSize").locator(".set-scope")).to_have_text("This device only")

    row(here.page, "kernel.textSize").get_by_role("combobox").select_option("18 px")

    expect(here.page.locator("html")).to_have_attribute("data-text-size", "18")
    assert here.page.evaluate(body_size) == "18px"
    elsewhere.page.reload()
    expect(elsewhere.page.locator("html")).to_have_attribute("data-text-size", "14")
    assert elsewhere.page.evaluate(body_size) == "14px"
    here.close()
    elsewhere.close()


def test_a_change_survives_a_restart_of_the_kernel(browser: Browser, tmp_path: Path) -> None:
    data, port = with_plugin(tmp_path / "data"), free_port()
    with served(data, port, FakeHarness()) as first:
        opened = open_page(browser, first.address)
        page = opened.page
        show(page, "Every setting")
        row(page, "every-setting.tone").get_by_role("radio", name="Plain").click()
        expect(page.locator("#settings-saved")).to_have_text("Saved")

    with served(data, port, FakeHarness()):
        expect(page.locator("#connection")).to_be_hidden(timeout=5 * SECOND)
        page.reload()
        show(page, "Every setting")
        expect(row(page, "every-setting.tone").get_by_role("radio", name="Plain")).to_be_checked()
    opened.close()


REFUSED_STORAGE = """
Object.defineProperty(window, 'localStorage', {
    get() { throw new DOMException('The storage is off', 'SecurityError'); },
});
"""
THEMES_SHOWN = """
window.themesShown = [];
new MutationObserver(() => window.themesShown.push(document.documentElement.dataset.theme))
    .observe(document, { subtree: true, attributeFilter: ['data-theme'] });
"""


def test_without_browser_storage_the_page_connects_and_follows_its_settings(
    browser: Browser, kernel: Served
) -> None:
    context = browser.new_context(color_scheme="light")
    context.add_init_script(REFUSED_STORAGE)
    opened = Opened(context, kernel.address)
    page = opened.page
    show(page, "General")

    row(page, "kernel.theme").get_by_role("radio", name="Dark").click()
    row(page, "kernel.textSize").get_by_role("combobox").select_option("18 px")

    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("html")).to_have_attribute("data-text-size", "18")
    kernel.call("kernel.settings.reset", {"key": "kernel.theme"})
    expect(page.locator("html")).to_have_attribute("data-theme", "light", timeout=SECOND)
    opened.close()


def with_earlier_theme(opened: Opened, theme: str) -> None:
    """Make the browser hold the theme the page chose before the kernel kept it, and load
    the page again."""
    page = opened.page
    page.evaluate(f"localStorage.clear(); localStorage.setItem('qoqpit.theme', '{theme}')")
    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")


def test_a_theme_chosen_before_the_kernel_kept_it_stays_and_becomes_the_kernels(
    browser: Browser, kernel: Served
) -> None:
    context = browser.new_context(color_scheme="light")
    context.add_init_script(THEMES_SHOWN)
    opened, other = Opened(context, kernel.address), open_page(browser, kernel.address)

    with_earlier_theme(opened, "dark")

    page = opened.page
    expect(other.page.locator("html")).to_have_attribute("data-theme", "dark", timeout=SECOND)
    theme = kernel.call("kernel.settings.get", {"key": "kernel.theme"})
    assert (theme["value"], theme["isSet"]) == ("dark", True)
    assert page.evaluate("localStorage.getItem('qoqpit.theme')") is None
    shown = page.evaluate("window.themesShown")
    assert "dark" in shown
    assert "light" not in shown
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")

    kernel.call("kernel.settings.reset", {"key": "kernel.theme"})
    expect(page.locator("html")).to_have_attribute("data-theme", "light", timeout=SECOND)
    page.reload()
    other.page.reload()
    for window in (page, other.page):
        expect(window.locator("body")).to_have_attribute("data-connection", "connected")
        expect(window.locator("html")).to_have_attribute("data-theme", "light")
    assert not kernel.call("kernel.settings.get", {"key": "kernel.theme"})["isSet"]
    opened.close()
    other.close()


def test_a_theme_the_kernel_already_has_wins_over_one_chosen_before(
    browser: Browser, kernel: Served
) -> None:
    kernel.call("kernel.settings.set", {"key": "kernel.theme", "value": "light"})
    opened = open_page(browser, kernel.address, scheme="dark")

    with_earlier_theme(opened, "dark")

    page = opened.page
    expect(page.locator("html")).to_have_attribute("data-theme", "light", timeout=SECOND)
    assert stored(kernel, "kernel.theme") == "light"
    page.wait_for_function("localStorage.getItem('qoqpit.theme') === null")
    opened.close()


def test_the_search_finds_pages_by_their_settings_and_shows_only_those_rows(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel.address)
    page = opened.page
    page.click("#open-settings")
    search = page.get_by_role("searchbox", name="Search settings")

    search.fill("retries")
    expect(page.locator(".set-item")).to_have_text(["Every setting"])
    expect(page.locator("#settings-page-title")).to_have_text("Every setting")
    expect(page.locator(".set-row .set-label")).to_have_text(["Retries"])
    search.fill("no such setting")
    expect(page.locator(".set-no-match")).to_have_text("No settings match.")
    search.press("Escape")
    expect(search).to_have_value("")
    show(page, "General")
    sections = ["Appearance", "Sessions", "Spending", "Other"]
    expect(page.locator(".set-section")).to_have_text(sections)
    expect(row(page, "kernel.theme").get_by_role("radio", name="As the system")).to_be_checked()
    opened.close()


def test_a_list_setting_is_edited_as_rows_and_stored_as_its_json(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel.address)
    page = opened.page
    show(page, "General")
    prices = page.locator('.set-list[data-key="kernel.prices"]')
    expect(prices.locator(".set-list-empty")).to_have_text("No models yet.")

    prices.get_by_role("button", name="Add a model").click()
    editor = prices.locator(".set-editor")
    for name, value in [("model", "gpt-test"), ("freshInput", "-1"), ("cacheWrite", "2.5")]:
        editor.locator(f'input[name="{name}"]').fill(value)
    editor.get_by_role("button", name="Add model").click()
    expect(editor.locator(".set-error")).to_have_text("Cache read is needed.")
    editor.locator('input[name="cacheRead"]').fill("0.2")
    editor.locator('input[name="output"]').fill("10")
    editor.get_by_role("button", name="Add model").click()
    expect(editor.locator(".set-error")).to_contain_text("greater than or equal to 0")
    editor.locator('input[name="freshInput"]').fill("2")
    editor.get_by_role("button", name="Add model").click()

    entry = prices.locator(".set-entry")
    expect(entry.locator(".set-label")).to_have_text("gpt-test")
    expect(entry.locator("p")).to_have_text(
        "Fresh input 2 · Cache write 2.5 · Cache read 0.2 · Output 10"
    )
    rates = {"freshInput": 2, "cacheWrite": 2.5, "cacheRead": 0.2, "output": 10}
    assert json.loads(str(stored(kernel, "kernel.prices"))) == {"gpt-test": rates}
    entry.get_by_role("button", name="Edit gpt-test").click()
    editor.locator('input[name="output"]').fill("12")
    editor.get_by_role("button", name="Save").click()
    expect(entry.locator("p")).to_contain_text("Output 12")
    assert json.loads(str(stored(kernel, "kernel.prices")))["gpt-test"]["output"] == 12
    entry.get_by_role("button", name="Remove gpt-test").click()
    expect(prices.locator(".set-list-empty")).to_have_text("No models yet.")
    assert json.loads(str(stored(kernel, "kernel.prices"))) == {}
    opened.close()


def test_an_offered_setting_is_a_list_of_what_its_method_finds_and_keeps_its_value(
    browser: Browser, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    shutil.copytree(PLUGIN.with_name("offered-setting"), data / "plugins" / "offered-setting")
    with served(data, free_port(), FakeHarness()) as kernel:
        opened = open_page(browser, kernel.address)
        page = opened.page
        show(page, "Offered setting")
        image = row(page, "offered-setting.image").get_by_label("Image")
        expect(image.locator("option")).to_have_text(
            ["localhost/gone:0 (not found)", "localhost/base:1", "localhost/python:3"]
        )
        expect(image).to_have_value("localhost/gone:0")
        image.select_option("localhost/python:3")
        expect(page.locator("#settings-saved")).to_have_text("Saved")
        expect(image.locator("option")).to_have_text(["localhost/base:1", "localhost/python:3"])
        stored_image = stored(kernel, "offered-setting.image")
        opened.close()

    assert stored_image == "localhost/python:3"

"""The plugins' screens in a browser: the guide's example enabled from the settings window,
its sidebar tab and its session view using the public API, the theme, disabling it, and
screens that pry or break kept from the page."""

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, FrameLocator, Page, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.plugin_folders import manifest, write_guide_examples, write_plugin
from tests.test_page import PAGE_FILES

SECOND = 1000
LOADED = ("screen-client.js",)
SCREEN = (
    '\n[[contributes.screens.entries]]\nid = "{id}"\ntitle = "{title}"\nplace = "{place}"\n'
    'entry = "{id}.html"\n'
)
HTML = (
    "<!doctype html>\n<html lang='en'>\n<head>\n<meta charset='utf-8'>\n<title>{id}</title>\n"
    "<script type='module' src='{id}.js'></script>\n</head>\n<body><p id='results'></p></body>\n"
    "</html>\n"
)
FAULTY = """import { connect } from '/screen-client.js';

await connect();
document.getElementById('results').textContent = 'About to break';
setTimeout(() => { throw new Error('This screen is broken'); }, 0);
setTimeout(() => { for (;;) { /* never answers again */ } }, 300);
"""
SILENT = "document.getElementById('results').textContent = 'Never connects';\n"
PRYING = """import { connect } from '/screen-client.js';

const results = {};
async function attempt(name, work) {
  try {
    await work();
    results[name] = 'allowed';
  } catch {
    results[name] = 'refused';
  }
}
async function fetched(address, options) {
  const answer = await fetch(address, options);
  if (!answer.ok) throw new Error(String(answer.status));
}
function opened(address) {
  return new Promise((resolve, reject) => {
    const socket = new WebSocket(address);
    socket.onopen = resolve;
    socket.onerror = reject;
  });
}

const qoqpit = await connect();
const info = '{"jsonrpc": "2.0", "id": 1, "method": "kernel.info"}';
await attempt('read the page', () => parent.document.body.innerHTML);
await attempt('restyle the page', () => { parent.document.body.style.display = 'none'; });
await attempt('read the page storage', () => localStorage.getItem('qoqpit.session'));
await attempt('call the API itself', () => fetched('/api/v1', { method: 'POST', body: info }));
await attempt('open the WebSocket', () => opened(`ws://${location.host}/api/v1/ws`));
await attempt('read the page files', () => fetched('/app.js'));
await attempt('read another plugin file', () => fetched('/plugins/overview/overview.js'));
await attempt('import another plugin module', () => import('/plugins/overview/details.js'));
await attempt('load from another site', () => fetched('https://example.com/'));
const ping = { topics: ['kernel.ping'] };
await attempt('subscribe as the page', () => qoqpit.call('kernel.subscribe', ping));
const reload = { type: 'request', name: 'reload', params: {} };
await attempt('ask for anything else', () => qoqpit.send(reload));
await attempt('show a long message', () => qoqpit.showMessage('x'.repeat(301)));
await attempt('call the API through the page', () => qoqpit.call('kernel.info'));
document.getElementById('results').textContent = JSON.stringify(results);
"""


def write_screen_plugin(plugins: Path, id: str, place: str, script: str) -> None:
    write_plugin(
        plugins,
        id,
        {
            "plugin.toml": manifest(id, static='"web"')
            + SCREEN.format(id=id, title=id.title(), place=place),
            f"web/{id}.html": HTML.format(id=id),
            f"web/{id}.js": script,
        },
    )


async def overview_disabled(kernel: Kernel) -> None:
    await kernel.call("kernel.plugins.disable", {"id": "overview"})


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    data = tmp_path / "data"
    write_guide_examples(data / "plugins")
    write_screen_plugin(data / "plugins", "faulty", "sidebar", FAULTY)
    write_screen_plugin(data / "plugins", "prying", "session", PRYING)
    write_screen_plugin(data / "plugins", "silent", "sidebar", SILENT)
    with served(data, free_port(), FakeHarness(), overview_disabled) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.context.close()


def create(kernel: Served, name: str, folder: str) -> str:
    params = {"harness": "fake", "place": "fake", "folder": folder, "name": name}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    return id


def open_settings(page: Page, name: str) -> None:
    page.click("#open-settings")
    page.locator("#settings-nav").get_by_role("button", name=name, exact=True).click()


def switch_plugin(page: Page, name: str) -> None:
    open_settings(page, "Plugins")
    page.get_by_role("switch", name=f"Enable {name}").click()
    page.click("#settings-close")


def choose_setting(page: Page, key: str, option: str) -> None:
    open_settings(page, "General")
    row = page.locator(f'.set-row[data-key="{key}"]')
    expect(row.locator("select, [role=radio]").first).to_be_attached()
    segment = row.get_by_role("radio", name=option, exact=True)
    if segment.count() > 0:
        segment.click()
    else:
        row.get_by_role("combobox").select_option(option)
    page.click("#settings-close")


def status(kernel: Served, path: str) -> int:
    try:
        with urllib.request.urlopen(f"{kernel.address.rstrip('/')}{path}", timeout=5) as answer:
            return int(answer.status)
    except urllib.error.HTTPError as error:
        return error.code


def background(frame: FrameLocator) -> str:
    colour: str = frame.locator("body").evaluate("(body) => getComputedStyle(body).backgroundColor")
    return colour


def font_size(frame: FrameLocator) -> str:
    size: str = frame.locator("body").evaluate("(body) => getComputedStyle(body).fontSize")
    return size


def assert_only_own_traffic(opened: Opened, kernel: Served) -> None:
    """The page's requests were its static files, the harnesses' marks Settings draws, the
    example plugin's entries, which carry the rest of its screens, and the API only."""
    origin = kernel.address.rstrip("/")
    api = {f"{origin}/api/v1", f"ws://{origin.removeprefix('http://')}/api/v1/ws"}
    static = {f"{origin}/{name}" for name in (*PAGE_FILES, *LOADED)}
    harnesses = kernel.call("kernel.harnesses.list")["harnesses"]
    marks = {f"{origin}{harness['mark']}" for harness in harnesses if harness.get("mark")}
    plugin = {
        request
        for request in opened.requests
        if request.startswith(f"{origin}/plugins/") and request not in marks
    }
    requested = {request.split("#")[0] for request in plugin}
    entries = {f"{origin}/plugins/overview/{name}" for name in ("overview.html", "details.html")}
    assert requested >= entries
    assert not [request for request in requested if request.endswith((".js", ".css"))]
    outside = set(opened.requests) - api - static - marks - plugin
    assert outside == set(), outside
    assert all(request.startswith(f"{origin}/plugins/overview/") for request in plugin)


def test_the_example_plugin_is_enabled_and_its_screens_use_the_public_api(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    create(kernel, "Fix the login flow", "/work/login")
    expect(page.locator(".screen-tab")).to_have_text(["Faulty", "Silent", "Tasks"])

    switch_plugin(page, "Overview")
    tab = page.locator(".screen-tab", has_text="Overview")
    expect(tab).to_be_visible()
    tab.click()
    expect(page.locator("#title")).to_have_text("Overview")
    expect(tab).to_have_attribute("aria-current", "page")
    overview = page.frame_locator("#screen iframe:visible")
    session = overview.get_by_role("button", name="Fix the login flow: idle")
    expect(session).to_be_visible()

    create(kernel, "Write the notes", "/work/notes")
    expect(overview.get_by_role("button", name="Write the notes: idle")).to_be_visible()
    session.click()
    expect(page.locator("#title")).to_have_text("Fix the login flow")
    expect(page.locator(".row[aria-current=true] .row-name")).to_have_text("Fix the login flow")
    expect(page.locator(".workspace")).to_be_visible()

    view_button(page, "Details").click()
    details = page.frame_locator(".screen-view:visible iframe")
    expect(details.locator("#folder")).to_have_text("/work/login")
    page.locator(".row", has_text="Write the notes").locator(".row-main").click()
    expect(page.locator("#chat")).to_be_visible()
    view_button(page, "Details").click()
    expect(details.locator("#name")).to_have_text("Write the notes")
    page.locator(".row", has_text="Fix the login flow").locator(".row-main").click()
    expect(details.locator("#name")).to_have_text("Fix the login flow")
    page.locator(".row", has_text="Write the notes").locator(".row-main").click()
    expect(details.locator("#folder")).to_have_text("/work/notes")
    details.locator("body").evaluate("() => { window.kept = true; }")
    view_button(page, "Chat").click()
    expect(page.locator(".screen-view iframe")).to_be_hidden()
    view_button(page, "Details").click()
    assert details.locator("body").evaluate("() => window.kept") is True
    details.get_by_role("button", name="Tell me the folder").click()
    expect(page.locator("#toast")).to_have_text("Details: The folder is /work/notes")

    assert background(details) == "rgb(255, 255, 255)"
    choose_setting(page, "kernel.theme", "Dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(details.locator("html")).to_have_attribute("data-theme", "dark")
    assert background(details) == "rgb(30, 30, 30)"
    assert font_size(details) == "14px"
    choose_setting(page, "kernel.textSize", "18 px")
    expect(page.locator("html")).to_have_attribute("data-text-size", "18")
    expect(details.locator("body")).to_have_css("font-size", "18px")

    assert_only_own_traffic(opened, kernel)
    assert opened.errors == []
    assert opened.console == []


def test_disabling_the_plugin_takes_its_tab_view_and_files_at_once(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    page.evaluate("window.notReloaded = true")
    create(kernel, "Fix the login flow", "/work/login")
    switch_plugin(page, "Overview")
    page.locator(".screen-tab", has_text="Overview").click()
    expect(page.frame_locator("#screen iframe:visible").locator("h1")).to_have_text("Every session")
    expect(page.locator("#sessions")).to_be_hidden()
    page.locator("#show-sessions").click()
    page.locator("#sessions .row-main").click()
    view_button(page, "Details").click()
    assert status(kernel, "/plugins/overview/overview.html") == 200

    switch_plugin(page, "Overview")
    expect(page.locator(".screen-tab", has_text="Overview")).to_have_count(0)
    expect(view_button(page, "Details")).to_have_count(0)
    expect(page.locator("iframe[src*='/plugins/overview/']")).to_have_count(0)
    expect(page.locator("#chat")).to_be_visible()
    assert status(kernel, "/plugins/overview/overview.html") == 404

    switch_plugin(page, "Overview")
    expect(page.locator(".screen-tab", has_text="Overview")).to_be_visible()
    expect(view_button(page, "Details")).to_be_visible()
    assert status(kernel, "/plugins/overview/overview.html") == 200
    assert page.evaluate("window.notReloaded") is True


def test_a_plugin_that_failed_is_listed_with_its_reason(browser: Browser, tmp_path: Path) -> None:
    data = tmp_path / "data"
    write_plugin(data / "plugins", "broken", {"plugin.toml": manifest("broken", static='"gone"')})
    with served(data, free_port(), FakeHarness()) as kernel:
        opened = Opened(browser.new_context(), kernel.address)
        open_settings(opened.page, "Plugins")
        row = opened.page.locator(".plugin[data-id=broken]")
        expect(row.locator(".plugin-state")).to_have_text("Failed to load")
        expect(row.locator(".plugin-reason")).to_contain_text("static: ")
        expect(row.locator(".plugin-reason")).to_contain_text("is not a folder inside the plugin")
        expect(row.get_by_role("switch")).not_to_be_checked()
        opened.close()


def test_a_screen_cannot_read_the_page_another_plugins_files_or_the_api(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    create(kernel, "Fix the login flow", "/work/login")
    page.locator("#sessions .row-main").click()
    view_button(page, "Prying").click()

    results = page.frame_locator(".screen-view:visible iframe").locator("#results")
    expect(results).not_to_be_empty(timeout=5 * SECOND)
    outcome = json.loads(results.text_content() or "{}")
    assert outcome.pop("call the API through the page") == "allowed"
    assert outcome == dict.fromkeys(
        (
            "read the page",
            "restyle the page",
            "read the page storage",
            "call the API itself",
            "open the WebSocket",
            "read the page files",
            "read another plugin file",
            "import another plugin module",
            "load from another site",
            "subscribe as the page",
            "ask for anything else",
            "show a long message",
        ),
        "refused",
    )
    expect(page.locator("body")).to_be_visible()
    expect(page.locator("#toast")).to_be_hidden()
    assert opened.errors == []


def test_a_screen_that_throws_and_loops_leaves_the_page_usable(
    isolated_browser: Browser, kernel: Served
) -> None:
    """The page keeps working while a screen loops only where the browser runs the screen's
    frame in a process of its own; the page closes a screen that stops answering."""
    opened = Opened(isolated_browser.new_context(), kernel.address)
    page = opened.page
    page.evaluate(
        "import('/screen-host.js')"
        ".then(({ LIMITS }) => Object.assign(LIMITS, { ping: 200, answer: 4000 }))"
    )
    create(kernel, "Fix the login flow", "/work/login")
    page.locator(".screen-tab", has_text="Faulty").click()
    faulty = page.frame_locator("#screen iframe:visible").locator("#results")
    expect(faulty).to_have_text("About to break")
    page.wait_for_timeout(500)

    page.locator("#show-sessions").click()
    page.locator("#sessions .row-main").click()
    expect(page.locator("#title")).to_have_text("Fix the login flow")
    expect(page.get_by_role("textbox", name="Message")).to_have_attribute(
        "placeholder", "Message Fix the login flow"
    )
    open_settings(page, "Plugins")
    plugin = page.locator(".plugin[data-id=faulty]")
    expect(plugin.locator(".plugin-state")).to_have_count(0)
    expect(plugin.get_by_role("switch", name="Enable Faulty")).to_be_checked()
    page.click("#settings-close")

    page.locator(".screen-tab", has_text="Faulty").click()
    expect(page.locator("#screen .screen-stopped")).to_contain_text(
        "Faulty stopped responding and was closed.", timeout=8 * SECOND
    )
    expect(page.locator("#screen iframe")).to_have_count(0)
    page.get_by_role("button", name="Load it again").click()
    expect(faulty).to_have_text("About to break")
    assert set(opened.errors) == {"This screen is broken"}, "only the screen's own error"
    opened.context.close()


def test_a_screen_that_never_connects_says_so_and_can_be_loaded_again(
    opened: Opened,
) -> None:
    page = opened.page
    page.evaluate("import('/screen-host.js').then(({ LIMITS }) => { LIMITS.answer = 1500; })")
    page.locator(".screen-tab", has_text="Silent").click()
    silent = page.frame_locator("#screen iframe:visible").locator("#results")
    expect(silent).to_have_text("Never connects")

    stopped = page.locator("#screen .screen-stopped")
    expect(stopped).to_contain_text("Silent did not connect to the page and was closed.")
    page.get_by_role("button", name="Load it again").click()
    expect(silent).to_have_text("Never connects")
    expect(stopped).to_have_count(0)
    assert opened.errors == []

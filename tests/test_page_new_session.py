"""The New session window asks only for the agent, the folder and the kind, with the rest
folded under Advanced and filled from Settings → Default sessions, whose All agents page
holds what the window opens with and whose harness pages carry the harnesses' logos."""

import re
import time
from collections.abc import Callable, Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served, unfold_advanced
from tests.page_modules import modules, run

LAST = "/work/acme-shop"


@pytest.fixture
def kernel() -> Iterator[Served]:
    with served(None, free_port(), FakeHarness()) as serving:
        for folder in ("/work/acme-docs", LAST):
            serving.call(
                "kernel.sessions.create", {"harness": "fake", "place": "fake", "folder": folder}
            )
        yield serving


@pytest.fixture
def page(browser: Browser, kernel: Served) -> Iterator[Page]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened.page
    opened.close()


def stored(kernel: Served, key: str) -> object:
    return kernel.call("kernel.settings.get", {"key": key})["value"]


def wait_for(done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not done():
        assert time.monotonic() < deadline, "not done within 5 seconds"
        time.sleep(0.05)


def test_the_window_asks_only_for_the_agent_the_folder_and_the_kind_and_starts_so(
    page: Page, kernel: Served
) -> None:
    kernel.call("kernel.settings.set", {"key": "kernel.sessions.harness", "value": "fake"})
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")

    expect(dialog.get_by_role("radio", name="Fake")).to_be_checked()
    expect(dialog.get_by_role("textbox", name="Folder")).to_have_value(LAST)
    expect(dialog.get_by_role("button", name="Kind of agent")).to_contain_text("None")
    expect(dialog.get_by_role("textbox", name="First message")).to_have_count(0)
    for folded in ("Model", "Place", "Name", "Permission mode", "Work in", "Run in PRoot"):
        expect(dialog.get_by_label(folded)).to_be_hidden()
    expect(dialog.get_by_text("Start lets")).to_be_hidden()
    expect(dialog.get_by_text("Starts as")).to_have_count(0)
    expect(dialog.locator(".advanced-summary")).to_have_text("Default model · Fake place")

    dialog.get_by_role("button", name="Recent folders").click()
    menu = page.get_by_role("menu", name="Recent folders")
    expect(menu.locator(".menu-label")).to_have_text([LAST, "/work/acme-docs"])
    menu.locator(".menu-row", has_text="/work/acme-docs").click()
    expect(dialog.get_by_role("textbox", name="Folder")).to_have_value("/work/acme-docs")
    unfold_advanced(dialog)
    expect(dialog.get_by_text("For this session only.")).to_be_visible()
    dialog.get_by_role("button", name="Start session", exact=True).click()
    expect(dialog).to_be_hidden()

    newest = kernel.call("kernel.sessions.list")["sessions"][-1]
    assert (newest["harness"], newest["place"], newest["folder"]) == (
        "fake",
        "fake",
        "/work/acme-docs",
    )


def test_all_agents_holds_what_the_window_opens_with(page: Page, kernel: Served) -> None:
    page.click("#open-settings")
    nav = page.locator("#settings-nav")
    expect(nav.locator(".set-group-label")).to_contain_text(["Qoqpit", "Default sessions"])
    expect(nav.locator(".set-item", has_text="Claude Code").locator(".set-mark")).to_be_visible()
    nav.locator(".set-item", has_text="All agents").click()
    body = page.locator("#settings-body")

    agent = body.get_by_label("Agent", exact=True)
    expect(agent.locator("option").first).to_have_text(re.compile("^First offered: "))
    agent.select_option(label="Fake")
    expect(page.locator("#settings-saved")).to_have_class("set-saved on")
    place = body.get_by_label("Place", exact=True)
    expect(place.locator("option").first).to_have_text("First that answers: Fake place")
    place.select_option(label="Fake place")
    folder = body.get_by_label("Folder", exact=True)
    expect(folder.locator("option").first).to_have_text(f"The last session's folder ({LAST})")
    folder.select_option(label="Another folder…")
    body.get_by_role("textbox", name="Another folder").fill("/srv/app")
    body.get_by_role("button", name="Save").click()
    body.get_by_role("radio", name="The folder itself").click()
    body.get_by_role("switch", name="Run in PRoot").check()
    wait_for(lambda: stored(kernel, "kernel.sessions.proot") is True)
    assert [
        stored(kernel, f"kernel.sessions.{name}")
        for name in ("harness", "place", "folder", "worktree")
    ] == ["fake", "fake", "/srv/app", "never"]

    nav.locator(".set-item", has_text="Fake").click()
    expect(page.locator("#settings-page-title")).to_have_text("Fake")
    expect(body.get_by_role("region", name="Fake").get_by_label("Effort")).to_be_attached()
    page.click("#settings-close")

    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    expect(dialog.get_by_role("radio", name="Fake")).to_be_checked()
    expect(dialog.get_by_role("textbox", name="Folder")).to_have_value("/srv/app")
    unfold_advanced(dialog)
    expect(dialog.get_by_role("checkbox", name="Run in PRoot")).to_be_checked()
    expect(dialog.get_by_label("Work in")).to_have_value("folder")
    dialog.get_by_role("button", name="Settings → Default sessions").click()
    expect(page.locator("#settings-page-title")).to_have_text("All agents")


def test_the_window_s_defaults_are_worked_out_from_the_sessions_and_the_settings(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const create = await import('/session-create.js');
            const defaults = await import('/session-defaults.js');
            const sessions = [
                { folder: '/a', created: '2026-12-01' }, { folder: '/b', created: '2026-12-03' },
                { folder: '/a', created: '2026-12-02' }, { folder: '', created: '2026-12-04' }];
            const recent = create.recentFolders(sessions);
            const places = [
                { id: 'gone', name: 'Gone', reachable: false, reason: 'asleep' },
                { id: 'local', name: 'This computer', reachable: true }];
            return {
                recent,
                kept: create.startFolder('/kept', recent),
                last: create.startFolder('', recent),
                none: create.startFolder('', []),
                agents: defaults.agentOptions([{ id: 'c', name: 'Claude Code' }])
                    .map((o) => o.label),
                places: defaults.placeOptions(places).map((o) => o.label),
                folders: defaults.folderOptions(recent, '/kept').map((o) => o.label),
                unread: create.windowValues(null),
            };
            """,
        )

    assert result["recent"] == ["/b", "/a"]
    assert (result["kept"], result["last"], result["none"]) == ("/kept", "/b", "")
    assert result["agents"] == ["First offered: Claude Code", "Claude Code"]
    assert result["places"] == [
        "First that answers: This computer",
        "Gone (asleep)",
        "This computer",
    ]
    assert result["folders"] == [
        "The last session's folder (/b)",
        "/kept",
        "/b",
        "/a",
        "Another folder…",
    ]
    assert result["unread"] == {
        "harness": "",
        "place": "",
        "folder": "",
        "worktree": "repository",
        "proot": False,
    }

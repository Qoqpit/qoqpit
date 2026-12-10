"""A session's Properties in a browser against a kernel with the fake harness: opened from
its head's More, by mouse and by keyboard, and from the Files panel's menu, whose head names
no folder; the place, the folder, the agent with its mark, the model, the id, when it started
and the group, each copied with one click and said so to a screen reader; Escape and Close
give the focus back to what opened it; the dialog fits a telephone. And the logic of its rows,
run as a module: a folder kept as typed, a worktree with its branch and a plain terminal."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.head import head_menu
from tests.kernel import free_port
from tests.page import Opened, Served, served, show_sidebar
from tests.page_modules import modules
from tests.sessions import IN_A_TERMINAL

Scheme = Literal["light", "dark"]
NAME = "Release notes"
LABELS = ["Place", "Folder", "Agent", "Model", "Session ID", "Started", "Group"]
KEYS = ["place", "folder", "agent", "model", "id", "started", "group"]


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def session(kernel: Served) -> dict[str, Any]:
    params = {"harness": "fake", "place": "fake", "folder": "/work/release", "name": NAME}
    made: dict[str, Any] = kernel.call("kernel.sessions.create", params)
    kernel.call("kernel.sessionGroups.create", {"name": "Writing", "sessions": [made["id"]]})
    return made


def opened_on(
    browser: Browser, kernel: Served, scheme: Scheme = "light", width: int = 1440, height: int = 900
) -> Opened:
    context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
    opened = Opened(context, kernel.address)
    page = opened.page
    page.evaluate("navigator.clipboard.writeText = async (text) => { window.copied = text; }")
    if width < 600:
        show_sidebar(page)
    opened.row(NAME).locator(".row-main").click()
    expect(page.locator("#title")).to_have_text(NAME)
    return opened


def properties(page: Page) -> Locator:
    return page.get_by_role("dialog", name="Properties")


def value(dialog: Locator, key: str) -> Locator:
    return dialog.locator(f'.property[data-key="{key}"]')


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_heads_more_opens_properties_which_copies_each_value_and_closes_by_keyboard(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    made = session(kernel)
    opened = opened_on(browser, kernel, scheme)
    page = opened.page
    menu = head_menu(page)
    labels = menu.locator(".menu-row .menu-label").all_text_contents()
    assert "Copy session ID" not in labels
    assert labels[-2:] == ["Properties", "End…"]
    menu.get_by_role("menuitem", name="Properties").click()
    dialog = properties(page)
    expect(dialog).to_have_accessible_description(NAME)
    expect(dialog.get_by_role("term")).to_have_text(LABELS)
    expect(value(dialog, "place").locator(".property-value")).to_have_text("Fake place")
    expect(value(dialog, "folder").locator(".property-value")).to_have_text("/work/release")
    expect(value(dialog, "branch")).to_have_count(0)
    expect(value(dialog, "agent").locator(".property-value")).to_have_text("Fake")
    expect(value(dialog, "agent").locator(".agent-glyph")).to_have_text("F")
    expect(value(dialog, "id").locator(".property-value")).to_have_text(made["id"])
    expect(value(dialog, "group").locator(".property-value")).to_have_text("Writing")
    started = value(dialog, "started").locator(".property-value")
    expect(started).to_have_attribute("title", made["created"])
    expect(started).not_to_have_text("")
    for key in KEYS:
        shown = value(dialog, key).locator(".property-value").inner_text()
        button = value(dialog, key).get_by_role("button", name="Copy ")
        button.click()
        assert page.evaluate("window.copied") == shown
        expect(button).to_have_attribute("title", "Copied")
    expect(dialog.get_by_role("status")).to_have_text("Group copied")
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_be_hidden()
    expect(page.locator("#session-menu")).to_be_focused()

    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name=f"More for {NAME}")).to_be_visible()
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    expect(page.get_by_role("menuitem", name="Properties")).to_be_focused()
    page.keyboard.press("Enter")
    expect(dialog).to_be_visible()
    assert dialog.evaluate("(dialog) => dialog.contains(document.activeElement)")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(page.locator("#session-menu")).to_be_focused()
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_files_panel_names_no_folder_and_its_menu_opens_the_same_properties_on_a_phone(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    session(kernel)
    opened = opened_on(browser, kernel, scheme, 390, 844)
    page = opened.page
    head_menu(page).get_by_role("menuitem", name="Show files").click()
    head = page.locator("#files .files-head")
    expect(head).to_be_visible()
    expect(head).to_have_text("Files")
    more = head.get_by_role("button", name="More for the files panel")
    more.click()
    page.get_by_role("menu", name="Files").get_by_role("menuitem", name="Properties").click()
    dialog = properties(page)
    expect(dialog.get_by_role("term")).to_have_text(LABELS)
    expect(value(dialog, "folder").locator(".property-value")).to_have_text("/work/release")
    box = dialog.bounding_box()
    assert box is not None
    assert box["x"] >= 0
    assert box["x"] + box["width"] <= 390
    assert dialog.evaluate("(dialog) => dialog.scrollWidth <= dialog.clientWidth")
    copy = value(dialog, "id").get_by_role("button", name="Copy session ID").bounding_box()
    assert copy is not None
    assert min(copy["width"], copy["height"]) >= 40
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(more).to_be_focused()
    opened.close()


ROWS = """async () => {
  const { propertyRows, AS_TYPED } = await import('/session-properties.js');
  const names = {
    harnesses: new Map([['claude', 'Claude Code']]), marks: new Map([['claude', '/m.svg']]),
    places: new Map([['local', 'This computer']]),
  };
  const base = {
    id: 's1', name: 'One', harness: 'claude', place: 'local', created: '2026-12-09T10:00:00Z',
  };
  const rows = (session, group = null) => propertyRows({ ...base, ...session }, names, group);
  const pick = (all, key) => all.find((row) => row.key === key);
  const typed = rows({ folder: 'proby', model: 'claude-sonnet-5-5', effort: 'xhigh' });
  const full = rows({ folder: '/home/vscode/proby' }, 'Work');
  const worktree = { path: '/w/.trees/a', branch: 'qoqpit/a', removed: false };
  const tree = rows({ folder: '/w', worktree });
  const plain = rows({ folder: '/w', plain: true });
  return {
    typed: [
      pick(typed, 'folder').help === AS_TYPED,
      pick(typed, 'model').value,
      pick(typed, 'agent').mark,
    ],
    full: [pick(full, 'folder').help, pick(full, 'group').value, pick(full, 'group').help],
    tree: [pick(tree, 'folder').value, pick(tree, 'folder').help, pick(tree, 'branch').value],
    keys: [tree.map((row) => row.key), full.map((row) => row.key)],
    place: [pick(full, 'place').value, pick(rows({ folder: '/w', place: 'gone' }), 'place').value],
    plain: plain.map((row) => row.key),
    alone: pick(rows({ folder: '/w' }), 'group').help,
  };
}"""


def test_the_rows_say_the_place_a_typed_folder_a_worktree_s_branch_and_a_plain_terminal(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        found = page.evaluate(ROWS)
    assert found["typed"] == [True, "Sonnet 5.5 · Extra high", {"drawing": "/m.svg"}]
    assert found["full"] == [None, "Work", None]
    assert found["tree"] == ["/w/.trees/a", "Worktree of /w", "qoqpit/a"]
    assert found["keys"] == [
        ["place", "folder", "branch", "agent", "model", "id", "started", "group"],
        ["place", "folder", "agent", "model", "id", "started", "group"],
    ]
    assert found["place"] == ["This computer", "gone"]
    assert found["plain"] == ["place", "folder", "id", "started", "group"]
    assert found["alone"] == "Not in a group"

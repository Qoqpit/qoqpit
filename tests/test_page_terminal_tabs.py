"""A session's terminals as tabs in its terminal view, in a browser: the agent's terminal
first with the chat's icon, then the plain terminals opened beside it, each keeping its
screen and running while another is shown, marked when it printed, renamed in place, closed
with a question while something runs in it, the tab chosen kept across a reload, and the
tabs the same on another page. The agent is a shell in the local place, a real tmux on the
test's own socket."""

import base64
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from tests.head import head_item, view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules
from tests.places import own_tmux
from tests.test_page_terminal import shell, start

SECOND = 1000


Scheme = Literal["light", "dark"]


@pytest.fixture
def kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SHELL", "/bin/sh")
    data = tmp_path / "data"
    with own_tmux(data), served(data, free_port(), shell()) as serving:
        yield serving


def opened_on(browser: Browser, kernel: Served, scheme: Scheme, width: int = 1200) -> Opened:
    context = browser.new_context(viewport={"width": width, "height": 700}, color_scheme=scheme)
    opened = Opened(context, kernel.address)
    opened.row("Shell").locator(".row-main").click()
    view_button(opened.page, "Terminal").click()
    expect(shown(opened.page)).to_contain_text("$", timeout=5 * SECOND)
    return opened


def tabs(page: Page) -> Locator:
    return page.locator("#terminal .terminal-tabs [role='tab']")


def shown(page: Page) -> Locator:
    return page.locator("#terminal .terminal-pane:not([hidden]) .xterm-rows")


def typed(kernel: Served, entry: dict[str, Any], text: str) -> None:
    data = base64.b64encode(text.encode()).decode()
    params = {"place": "local", "name": entry["terminal"], "data": data}
    kernel.call("kernel.terminals.send", params)


def tab(page: Page, name: str) -> Locator:
    return page.locator(".terminal-tab", has_text=name)


def beside(kernel: Served, session: dict[str, Any]) -> list[dict[str, Any]]:
    listed = kernel.call("kernel.plainTerminals.list")["terminals"]
    return [each for each in listed if each["beside"] == session["id"]]


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_terminals_beside_a_session_are_tabs_that_keep_their_screens_and_mark_output(
    browser: Browser, kernel: Served, tmp_path: Path, scheme: Scheme
) -> None:
    session = start(kernel, tmp_path / "work")
    opened = opened_on(browser, kernel, scheme)
    page = opened.page
    expect(tabs(page)).to_have_text(["Shell"])
    expect(page.locator("#terminal .terminal-tabs")).to_have_js_property("offsetHeight", 40)
    expect(page.locator("#terminal .terminal-tab")).to_have_js_property("offsetHeight", 30)
    expect(page.locator("#terminal .terminal-tab-close")).to_have_count(0)
    icons = page.locator("#terminal .terminal-tab-main path")
    expect(icons.first).to_have_attribute("d", "M4 5h16v11H10l-6 4z")

    head_item(page, "Open a terminal in this session's folder")
    expect(tabs(page)).to_have_text(["Shell", "Terminal 1"])
    expect(tabs(page).nth(1)).to_have_attribute("aria-selected", "true")
    expect(page.locator("#title")).to_have_text("Shell")
    [first] = beside(kernel, session)
    expect(shown(page)).to_contain_text("$", timeout=5 * SECOND)
    page.locator("#terminal .terminal-pane:not([hidden]) .xterm").click()
    page.keyboard.type("echo one-$((40+2))\n")
    expect(shown(page)).to_contain_text("one-42")

    page.get_by_role("button", name="New terminal in this session's folder").click()
    expect(tabs(page)).to_have_text(["Shell", "Terminal 1", "Terminal 2"])
    expect(tabs(page).nth(2)).to_have_attribute("aria-selected", "true")
    expect(shown(page)).to_contain_text("$", timeout=5 * SECOND)  # its prompt, not a dot later
    page.keyboard.press("Alt+Digit1")
    expect(tabs(page).nth(0)).to_have_attribute("aria-selected", "true")

    typed(kernel, first, "echo behind-$((6*7))\r")
    expect(tab(page, "Terminal 1").locator(".terminal-tab-printed")).to_be_visible()
    tabs(page).nth(0).press("ArrowRight")
    expect(tabs(page).nth(1)).to_be_focused()
    expect(page.locator(".terminal-tab-printed")).to_have_count(0)
    expect(shown(page)).to_contain_text("one-42")
    expect(shown(page)).to_contain_text("behind-42")

    page.reload()
    expect(tabs(page).nth(1)).to_have_attribute("aria-selected", "true")
    expect(shown(page)).to_contain_text("behind-42", timeout=5 * SECOND)
    other = opened_on(browser, kernel, scheme)
    expect(tabs(other.page)).to_have_text(["Shell", "Terminal 1", "Terminal 2"])
    expect(tabs(other.page).nth(0)).to_have_attribute("aria-selected", "true")
    other.close()
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_tab_is_renamed_in_place_and_closed_asking_only_while_something_runs_in_it(
    browser: Browser, kernel: Served, tmp_path: Path, scheme: Scheme
) -> None:
    session = start(kernel, tmp_path / "work")
    first = kernel.call("kernel.plainTerminals.start", {"beside": session["id"]})
    kernel.call("kernel.plainTerminals.start", {"beside": session["id"]})
    opened = opened_on(browser, kernel, scheme)
    other = opened_on(browser, kernel, scheme)
    page = opened.page
    expect(tabs(page)).to_have_text(["Shell", "Terminal 1", "Terminal 2"])
    expect(page.locator("#terminal .terminal-tab-close")).to_have_count(2)

    tabs(page).nth(2).dblclick()
    field = page.locator(".terminal-tab .rename")
    field.fill("Build")
    field.press("Enter")
    expect(tabs(page)).to_have_text(["Shell", "Terminal 1", "Build"])
    expect(tabs(other.page)).to_have_text(["Shell", "Terminal 1", "Build"])
    page.get_by_role("button", name="Close Build").click()
    expect(tabs(page)).to_have_text(["Shell", "Terminal 1"])
    expect(page.locator("#end-dialog")).to_be_hidden()

    tabs(page).nth(1).click()
    typed(kernel, first, "sleep 60\r")
    expect(shown(page)).to_contain_text("sleep 60")
    tab(page, "Terminal 1").hover()
    page.get_by_role("button", name="Close Terminal 1").click()
    dialog = page.locator("#end-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator(".lead")).to_contain_text("sleep still runs in it.")
    dialog.get_by_role("button", name="End terminal").click()
    expect(tabs(page)).to_have_text(["Shell"])
    expect(tabs(other.page)).to_have_text(["Shell"])
    expect(shown(page)).to_contain_text("$")
    assert beside(kernel, session) == []
    other.close()
    opened.close()


def test_from_the_chat_a_new_terminal_shows_in_its_tab_and_beside_the_chat_the_tabs_fit_narrow(
    browser: Browser, kernel: Served, tmp_path: Path
) -> None:
    session = start(kernel, tmp_path / "work")
    for name in ("Watch the logs of the nightly import", "Run the tests"):
        made = kernel.call("kernel.plainTerminals.start", {"beside": session["id"]})
        kernel.call("kernel.plainTerminals.rename", {"id": made["id"], "name": name})
    opened = opened_on(browser, kernel, "light", width=640)
    page = opened.page
    view_button(page, "Chat").click()
    head_item(page, "Open a terminal in this session's folder")
    expect(view_button(page, "Terminal")).to_have_attribute("aria-pressed", "true")
    expect(tabs(page)).to_have_count(4)
    expect(tabs(page).nth(3)).to_have_attribute("aria-selected", "true")
    view_button(page, "Chat and terminal").click()
    expect(page.locator("#chat")).to_be_visible()
    tabs(page).nth(2).click()
    expect(shown(page)).to_contain_text("$", timeout=5 * SECOND)
    fits = page.evaluate(
        """() => {
            const box = (node) => node.getBoundingClientRect();
            const middle = (part) => (part.top + part.bottom) / 2;
            const room = box(document.querySelector('#terminal'));
            const row = document.querySelector('#terminal .terminal-tabs');
            const parts = [...row.querySelectorAll('.terminal-tab, .terminal-tab-new')].map(box);
            const chosen = box(row.querySelector('.terminal-tab.chosen'));
            return {
                inside: box(row).right <= room.right + 0.5 && box(row).left >= room.left - 0.5,
                oneLine: parts.every((part) => Math.abs(middle(part) - middle(parts[0])) < 1),
                adder: box(row.querySelector('.terminal-tab-new')).right <= room.right + 0.5,
                chosen: chosen.left >= room.left - 0.5
                    && chosen.right <= room.right + 0.5,
            };
        }"""
    )
    opened.close()

    assert fits == dict.fromkeys(fits, True)


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_the_tabs_order_choice_and_close_question(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            const tabs = await import('/terminal-tabs.js');
            const harnesses = [{ id: 'cc', capabilities: { terminal: true } }];
            const session = { id: 's', name: 'Agent', harness: 'cc', terminal: 's' };
            const plain = (id, created, besides = 's') => (
                { id, name: id, plain: true, beside: besides, created, terminal: id });
            const entries = [session, plain('b', '2026-12-08T11:00:00Z'),
                plain('a', '2026-12-08T10:00:00Z'), plain('c', '2026-12-08T09:00:00Z', 'x')];
            const ids = (list) => list.map((tab) => [tab.id, tab.agent]);
            const stored = new Map();
            const storage = {
                getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v),
            };
            tabs.keepChosen(storage, 's', 'a');
            const list = tabs.tabsOf(session, entries, harnesses);
            return {
                ordered: ids(list),
                noAgent: ids(tabs.tabsOf({ ...session, harness: 'other' }, entries, harnesses)),
                alone: ids(tabs.tabsOf(entries[1], entries, harnesses)),
                kept: tabs.chosenTab(list, tabs.readChosen(storage).s),
                gone: tabs.chosenTab(list, 'c'),
                round: [tabs.tabAfter(list, 's', -1), tabs.tabAfter(list, 'b', 1)],
                broken: (stored.set('qoqpit.terminalTabs', '[1]'), tabs.readChosen(storage)),
                questions: [
                    tabs.closeQuestion({ busy: false, programs: [] }),
                    tabs.closeQuestion({ busy: true, programs: ['vim'] }),
                    tabs.closeQuestion({ busy: true, programs: ['make', 'tail', 'vim'] }),
                    tabs.closeQuestion({ busy: null, programs: [] }),
                ],
            };
        }"""
    )

    assert result == {
        "ordered": [["s", True], ["a", False], ["b", False]],
        "noAgent": [["a", False], ["b", False]],
        "alone": [["b", False]],
        "kept": "a",
        "gone": "s",
        "round": ["b", "s"],
        "broken": {},
        "questions": [
            None,
            "vim still runs in it.",
            "make, tail and vim still run in it.",
            "Whether something still runs in it cannot be told.",
        ],
    }

"""The mouse in the terminal view, in a browser: a web address and a link the program marks
open in a new tab on a click with Control, with no hold on the page, while anything else
stays text and a plain click does nothing; a drag copies its selection and says "Copied",
unless the setting is off, Shift drags a selection where the program takes the mouse, and a
clipboard the browser refuses is said once, the selection kept. A plain terminal on the
fake place shows what the test writes in it."""

from collections.abc import Iterator
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules

Scheme = Literal["light", "dark"]
SITE = "https://example.test"
LINES = (
    f"{SITE}/plain?q=1\r\n"
    f"\x1b]8;;{SITE}/marked\x1b\\Marked link\x1b]8;;\x1b\\\r\n"
    "ftp://example.test/file\r\n"
    "\x1b]8;;javascript:alert(1)\x1b\\Bad link\x1b]8;;\x1b\\\r\n"
    "alpha beta gamma\r\n"
)
COPY = "kernel.terminalCopyOnDrag"
CELL = """(text) => {
    const shown = '.terminal-pane:not([hidden]) .xterm-rows > div';
    for (const row of document.querySelectorAll(shown)) {
        const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
        let seen = '';
        const nodes = [];
        while (walker.nextNode()) {
            nodes.push([walker.currentNode, seen.length]);
            seen += walker.currentNode.data.replaceAll('\u00a0', ' ');
        }
        const at = seen.indexOf(text);
        if (at < 0) continue;
        const box = (offset) => {
            const [node, start] = nodes.findLast(([, start]) => start <= offset);
            const range = document.createRange();
            range.setStart(node, offset - start);
            range.setEnd(node, offset - start + 1);
            return range.getBoundingClientRect();
        };
        const [first, last] = [box(at), box(at + text.length - 1)];
        return { x: first.left + first.width / 2, y: (first.top + first.bottom) / 2,
                 endX: last.left + last.width / 2 };
    }
    return null;
}"""
COUNT_BUBBLES = """() => {
    window.bubbles = [];
    const bubble = (node) => node.classList?.contains('terminal-copied')
        && window.bubbles.push(node.textContent);
    const added = (changes) => changes.forEach((change) => change.addedNodes.forEach(bubble));
    new MutationObserver(added).observe(document, { childList: true, subtree: true });
}"""


@pytest.fixture
def place() -> FakePlace:
    return FakePlace()


@pytest.fixture
def kernel(place: FakePlace) -> Iterator[Served]:
    with served(None, free_port(), FakeHarness(), place=place) as serving:
        yield serving


def write(kernel: Served, place: FakePlace, entry: dict[str, Any], text: str) -> None:
    async def output() -> None:
        place.terminals_by_name[entry["terminal"]].output(text.encode())

    kernel.run(output)


def shown_terminal(
    browser: Browser, kernel: Served, place: FakePlace, scheme: Scheme, init: str | None = None
) -> tuple[Opened, dict[str, Any]]:
    entry = kernel.call("kernel.plainTerminals.start", {"place": "fake", "folder": "/w"})
    context = browser.new_context(viewport={"width": 1100, "height": 600}, color_scheme=scheme)
    context.route(f"{SITE}/**", lambda route: route.fulfill(body="<title>Away</title>"))
    if init is not None:
        context.add_init_script(init)
    context.add_init_script(f"({COUNT_BUBBLES})()")
    opened = Opened(context, kernel.address)
    opened.row("Terminal 1").locator(".row-main").click()
    rows = opened.page.locator(".terminal-pane:not([hidden]) .xterm-rows")
    expect(rows).to_be_visible()
    write(kernel, place, entry, LINES)
    expect(rows).to_contain_text("alpha beta gamma")
    return opened, entry


def at(page: Page, text: str) -> dict[str, float]:
    found: dict[str, float] | None = page.evaluate(CELL, text)
    assert found is not None, text
    return found


def click(page: Page, text: str, key: str | None = None) -> None:
    where = at(page, text)
    page.mouse.move(where["x"], where["y"])
    if key:
        page.keyboard.down(key)
    page.mouse.click(where["x"], where["y"])
    if key:
        page.keyboard.up(key)


def drag(page: Page, text: str, key: str | None = None) -> None:
    where = at(page, text)
    page.mouse.move(where["x"] - 2, where["y"])
    if key:
        page.keyboard.down(key)
    page.mouse.down()
    page.mouse.move(where["endX"] + 2, where["y"], steps=6)
    page.mouse.up()
    if key:
        page.keyboard.up(key)


def popups(context: BrowserContext) -> list[Page]:
    pages: list[Page] = []

    def keep(page: Page) -> None:
        pages.append(page)

    context.on("page", keep)
    return pages


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_web_address_and_a_marked_link_open_in_a_new_tab_and_nothing_else_does(
    browser: Browser, kernel: Served, place: FakePlace, scheme: Scheme
) -> None:
    opened, _ = shown_terminal(browser, kernel, place, scheme)
    page, context = opened.page, opened.context
    screen = page.locator(".terminal-pane:not([hidden]) .terminal-screen")
    opening = popups(context)

    where = at(page, "example.test/plain")
    page.mouse.move(where["x"], where["y"])
    expect(screen).to_have_attribute("title", f"{SITE}/plain?q=1\nCtrl+click to open the link")
    expect(page.locator(".terminal-pane:not([hidden]) .xterm-cursor-pointer")).to_have_count(1)
    click(page, "example.test/plain")
    for text in ("ftp://example", "Bad link"):
        click(page, text, "Control")
    page.wait_for_timeout(300)
    assert opening == []

    with context.expect_page() as plain:
        click(page, "example.test/plain", "Control")
    with context.expect_page() as marked:
        click(page, "Marked link", "Control")
    tabs = [plain.value, marked.value]
    for tab in tabs:
        tab.wait_for_load_state()
    assert [tab.url for tab in tabs] == [f"{SITE}/plain?q=1", f"{SITE}/marked"]
    assert [tab.evaluate("window.opener") for tab in tabs] == [None, None]
    page.mouse.move(5, 5)
    expect(screen).not_to_have_attribute("title", f"{SITE}/plain?q=1\nCtrl+click to open the link")
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_drag_copies_unless_turned_off_and_shift_selects_where_the_program_takes_the_mouse(
    browser: Browser, kernel: Served, place: FakePlace, scheme: Scheme
) -> None:
    opened, entry = shown_terminal(browser, kernel, place, scheme)
    page = opened.page
    opened.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=kernel.address)
    clipboard = "navigator.clipboard.readText()"

    drag(page, "alpha beta")
    expect(page.locator(".terminal-copied")).to_have_text("Copied")
    assert page.evaluate(clipboard) == "alpha beta"
    expect(page.locator(".terminal-copied")).to_have_count(0)

    kernel.call("kernel.settings.set", {"key": COPY, "value": False})
    page.wait_for_timeout(300)
    drag(page, "gamma")
    page.wait_for_timeout(300)
    assert page.evaluate(clipboard) == "alpha beta"
    page.keyboard.press("Control+KeyC")
    page.wait_for_function("async () => await navigator.clipboard.readText() === 'gamma'")
    kernel.call("kernel.settings.set", {"key": COPY, "value": True})
    page.wait_for_timeout(300)

    write(kernel, place, entry, "\x1b[?1000h\x1b[?1006h")
    page.wait_for_timeout(300)
    drag(page, "beta")
    page.wait_for_timeout(300)
    assert page.evaluate(clipboard) == "gamma"
    drag(page, "beta", "Shift")
    expect(page.locator(".terminal-copied")).to_have_text("Copied")
    assert page.evaluate(clipboard) == "beta"
    assert page.evaluate("window.bubbles") == ["Copied", "Copied"]
    opened.close()


REFUSING = """navigator.clipboard.writeText = () =>
    Promise.reject(new DOMException('Write permission denied.', 'NotAllowedError'));"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_refused_clipboard_is_said_once_and_the_selection_stays(
    browser: Browser, kernel: Served, place: FakePlace, scheme: Scheme
) -> None:
    opened, _ = shown_terminal(browser, kernel, place, scheme, init=REFUSING)
    page = opened.page

    drag(page, "alpha beta")
    refusal = page.locator(".terminal-copied.refused")
    expect(refusal).to_contain_text("The browser did not let the page copy")
    expect(page.locator(".terminal-pane:not([hidden]) .xterm-selection div")).not_to_have_count(0)
    drag(page, "gamma")
    page.wait_for_timeout(300)
    expect(page.locator(".terminal-pane:not([hidden]) .xterm-selection div")).not_to_have_count(0)
    assert len(page.evaluate("window.bubbles")) == 1
    opened.close()


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_only_web_addresses_open_and_only_with_the_link_key(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            const mouse = await import('/terminal-mouse.js');
            const opened = [];
            const open = (...args) => opened.push(args);
            const key = (meta, ctrl) => ({ metaKey: meta, ctrlKey: ctrl });
            return {
                web: ['https://a.test/x', 'http://a.test', 'ftp://a.test', 'javascript:alert(1)',
                      'file:///etc/passwd', 'a.test', 'mailto:me@a.test'].map(mouse.isWebAddress),
                opens: [mouse.openLink('https://a.test/x', open), mouse.openLink('data:,x', open)],
                opened,
                keys: [[key(false, true), false], [key(true, false), true],
                       [key(false, false), false], [key(true, true), true]]
                    .map(([event, mac]) => mouse.opensLink(event, mac)),
                drags: [mouse.dragged({ x: 0, y: 0 }, { x: 3, y: 0 }),
                        mouse.dragged({ x: 0, y: 0 }, { x: 3, y: 3 }),
                        mouse.dragged(null, { x: 9, y: 9 })],
                hints: [mouse.linkHint(true), mouse.linkHint(false)],
                kept: [mouse.within(5, 10, 20), mouse.within(30, 10, 20), mouse.within(15, 10, 9)],
            };
        }"""
    )

    assert result == {
        "web": [True, True, False, False, False, False, False],
        "opens": [True, False],
        "opened": [["https://a.test/x", "_blank", "noopener,noreferrer"]],
        "keys": [True, True, False, False],
        "drags": [False, True, False],
        "hints": ["⌘-click to open the link", "Ctrl+click to open the link"],
        "kept": [10, 20, 10],
    }

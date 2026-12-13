"""The sidebar's top in a browser against a kernel with the fake harness: Qoqpit's logo before
New session, and the tabs as the cockpit's, as wide as their words at the sidebar's left,
each 24 px high and 1 px apart; when they do not fit, the row scrolls sideways with no bar,
fades at the side that hides tabs and keeps the chosen tab in view. And the logic of the
fade and the scroll, run as a module."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served, show_sidebar
from tests.page_modules import modules
from tests.test_page import Scheme

MANY = """() => {
  const slot = document.querySelector('#screens');
  slot.hidden = false;
  for (const name of ['Overview', 'Pull requests', 'Reviews', 'Deployments', 'Last one']) {
    const tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'screen-tab';
    tab.innerHTML = `<span class="screen-title">${name}</span>`;
    slot.append(tab);
  }
  slot.lastElementChild.setAttribute('aria-current', 'page');
}"""


def fades(*sides: str) -> re.Pattern[str]:
    """The classes of a row that fades at `sides` ("l", "r") and at no other."""
    wanted = "".join(f"(?=.*\\bfade-{side}\\b)" for side in sides)
    unwanted = "".join(f"(?!.*\\bfade-{side}\\b)" for side in ("l", "r") if side not in sides)
    return re.compile(f"^{wanted}{unwanted}")


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_tabs_are_as_wide_as_their_words_at_the_sidebar_s_left(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    kernel.call("kernel.sessions.create", {"harness": "fake", "place": "fake", "folder": "/w"})
    context = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme=scheme)
    opened = Opened(context, kernel.address)
    page = opened.page
    bar = page.locator(".list-tabs")
    tabs = bar.locator(".list-tab:visible, .screen-tab:visible")
    expect(page.locator("#session-count")).to_have_text("1")
    sizes = page.evaluate(
        """() => {
          const box = (node) => node.getBoundingClientRect();
          const bar = document.querySelector('.list-tabs');
          const tabs = [...bar.querySelectorAll('.list-tab, .screen-tab')]
            .filter((tab) => tab.offsetParent !== null);
          return {
            side: box(document.querySelector('.sidebar')),
            newSession: box(document.querySelector('#new-session')),
            bar: box(bar),
            tabs: tabs.map((tab) => [box(tab).left, box(tab).width, box(tab).height,
              tab.scrollWidth - tab.clientWidth]),
            font: getComputedStyle(tabs[0]).fontSize,
            classes: [...bar.classList],
          };
        }"""
    )
    tabs_width = sum(each[1] for each in sizes["tabs"])
    assert sizes["bar"]["right"] < sizes["side"]["right"] - 8 - 20
    assert sizes["bar"]["width"] <= tabs_width + 2 * 2 + (len(sizes["tabs"]) - 1) * 1 + 1
    assert round(sizes["bar"]["left"] - sizes["side"]["left"]) == 8
    assert [each[2] for each in sizes["tabs"]] == [24] * len(sizes["tabs"])
    assert all(each[3] == 0 for each in sizes["tabs"])
    gaps = [
        round(after[0] - (before[0] + before[1]))
        for before, after in zip(sizes["tabs"], sizes["tabs"][1:], strict=False)
    ]
    assert gaps == [1] * len(gaps)
    assert sizes["font"] == "12px"
    assert "fade-l" not in sizes["classes"]
    assert "fade-r" not in sizes["classes"]
    expect(tabs.first).to_have_attribute("aria-current", "page")
    opened.close()


@pytest.mark.parametrize(("scheme", "width", "height"), [("light", 1440, 900), ("dark", 390, 844)])
def test_tabs_that_do_not_fit_scroll_sideways_and_fade_with_the_chosen_one_in_view(
    browser: Browser, kernel: Served, scheme: Scheme, width: int, height: int
) -> None:
    context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
    context.add_init_script("localStorage.setItem('qoqpit.sidebarWidth', '200')")
    opened = Opened(context, kernel.address)
    page = opened.page
    if width < 600:
        show_sidebar(page)
    expect(page.locator("#screens .screen-tab")).not_to_have_count(0)
    page.evaluate(MANY)
    bar = page.locator(".list-tabs")
    expect(bar).to_have_class(fades("l"))
    chosen = page.locator(".screen-tab", has_text="Last one")
    expect(chosen).to_be_in_viewport()
    seen = page.evaluate(
        """() => {
          const bar = document.querySelector('.list-tabs');
          const tab = bar.querySelector('.screen-tab[aria-current="page"]').getBoundingClientRect();
          const box = bar.getBoundingClientRect();
          return { inside: tab.left >= box.left - 1 && tab.right <= box.right + 1,
            tab: [tab.left, tab.right], box: [box.left, box.right],
            scrolled: bar.scrollLeft, bars: bar.offsetHeight - bar.clientHeight,
            mask: getComputedStyle(bar).maskImage };
        }"""
    )
    assert seen["inside"], seen
    assert seen["scrolled"] > 0
    assert seen["bars"] == 0
    assert seen["mask"].startswith("linear-gradient")
    bar.evaluate("(bar) => { bar.style.scrollBehavior = 'auto'; bar.scrollLeft = 0; }")
    expect(bar).to_have_class(fades("r"))
    bar.evaluate("(bar) => { bar.scrollLeft = 40; }")
    expect(bar).to_have_class(fades("l", "r"))
    opened.close()


def test_the_fade_and_the_scroll_follow_the_hidden_sides(browser: Browser) -> None:
    with modules(browser) as page:
        found = page.evaluate(
            """async () => {
              const { hiddenSides, scrollFor } = await import('/list-tabs.js');
              return {
                fits: hiddenSides(0, 200, 200),
                start: hiddenSides(0, 400, 200),
                middle: hiddenSides(100, 400, 200),
                end: hiddenSides(200, 400, 200),
                shown: scrollFor(60, 120, 0, 200),
                after: scrollFor(300, 360, 0, 200),
                before: scrollFor(20, 80, 150, 200),
              };
            }"""
        )
    assert found["fits"] == {"left": False, "right": False}
    assert found["start"] == {"left": False, "right": True}
    assert found["middle"] == {"left": True, "right": True}
    assert found["end"] == {"left": True, "right": False}
    assert found["shown"] is None
    assert found["after"] == 188
    assert found["before"] == 0


@pytest.mark.parametrize(("scheme", "width", "height"), [("light", 1440, 900), ("dark", 390, 844)])
def test_the_logo_starts_the_top_row_before_new_session(
    browser: Browser, kernel: Served, scheme: Scheme, width: int, height: int
) -> None:
    context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
    opened = Opened(context, kernel.address)
    page = opened.page
    if width < 600:
        show_sidebar(page)
    top = page.locator(".side-top")
    logo = top.locator("img.side-logo")
    expect(logo).to_have_attribute("src", "icon.svg")
    expect(logo).to_have_attribute("alt", "")
    found = top.evaluate(
        """(top) => {
          const box = (node) => node.getBoundingClientRect();
          const logo = top.querySelector('.side-logo');
          const items = [...top.children].filter((node) => node.offsetParent !== null);
          const [first, second] = items;
          const middle = (node) => box(node).top + box(node).height / 2;
          return {
            first: first === logo, second: second.id,
            size: [box(logo).width, box(logo).height],
            loaded: logo.complete && logo.naturalWidth > 0,
            centred: Math.abs(middle(logo) - middle(second)) <= 1,
            row: box(top).height - box(second).height,
            line: items.every((node) => Math.abs(middle(node) - middle(logo)) <= 1),
          };
        }"""
    )
    assert found["first"]
    assert found["second"] == "new-session"
    assert found["size"] == [20, 20]
    assert found["loaded"]
    assert found["centred"]
    assert found["line"]
    assert found["row"] == 14
    expect(page.get_by_role("img", name="Qoqpit")).to_have_count(0)
    opened.close()


def test_a_long_list_of_sessions_does_not_squeeze_the_tabs(
    browser: Browser, kernel: Served
) -> None:
    for _ in range(30):
        kernel.call("kernel.sessions.create", {"harness": "fake", "place": "fake", "folder": "/w"})
    context = browser.new_context(viewport={"width": 1440, "height": 600})
    page = Opened(context, kernel.address).page
    expect(page.locator("#session-count")).to_have_text("30")

    assert page.locator(".list-tabs").evaluate("bar => bar.scrollHeight - bar.clientHeight") == 0

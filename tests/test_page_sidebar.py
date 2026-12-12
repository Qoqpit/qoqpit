"""The sidebar's frame and status in a browser against a kernel with the fake harness: its
edge drags its width within its bounds, a button and a key collapse it and bring it back,
both kept across a reload; in a narrow window it takes the whole screen while nothing else
is shown and opens over the content from the session's head; above Settings the indicators,
the Place state plugin's disk and memory of the kernel's computer and another plugin's among
them, with a warning in words, gone with the plugin; the warning sign by Settings names a
place whose disk is nearly full and opens Settings; and Update reloads only on a press,
refusing while a message is being written."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel import status_methods
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.indicators import INDICATORS, Indicator
from qoqpit.kernel.places import PlaceState
from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules
from tests.place_state import MeasuredPlace, in_place_of_this_computer
from tests.test_page_session_changes import PARAMS, Scheme

MAX_WIDTH = 480
MIN_WIDTH = 200


class Queue:
    id = "queue.waiting"

    async def indicator(self) -> Indicator:
        return Indicator(
            id=self.id,
            label="Queue",
            value="38",
            detail="38 jobs wait, of at most 40.",
            share=0.95,
            level="warning",
            meaning="Nearly full, new jobs wait",
        )


@pytest.fixture
def local() -> MeasuredPlace:
    """The kernel's own computer, whose disk and memory the Place state plugin reads."""
    return MeasuredPlace("local", "This computer")


@pytest.fixture
def kernel(tmp_path: Path, local: MeasuredPlace) -> Iterator[Served]:
    async def with_queue_and_a_lost_place(kernel: Kernel) -> None:
        await in_place_of_this_computer(kernel, local)
        kernel.contributions.add(INDICATORS, "queue", Queue())
        kernel.place_changed("fake", PlaceState(reachable=False, reason="the network is down"))

    with served(tmp_path / "data", free_port(), FakeHarness(), with_queue_and_a_lost_place) as it:
        yield it


def opened(browser: Browser, kernel: Served, width: int = 1200, scheme: Scheme = "light") -> Opened:
    context = browser.new_context(viewport={"width": width, "height": 760}, color_scheme=scheme)
    return Opened(context, kernel.address)


def sidebar_width(page: Page) -> float:
    width: float = page.locator(".sidebar").evaluate("(node) => node.getBoundingClientRect().width")
    return width


def drag_edge(page: Page, to: float) -> None:
    edge = page.locator(".sidebar-edge").bounding_box()
    assert edge is not None
    page.mouse.move(edge["x"] + edge["width"] / 2, edge["y"] + 200)
    page.mouse.down()
    page.mouse.move(to, edge["y"] + 200, steps=5)
    page.mouse.up()


def test_the_edge_drags_the_width_within_its_bounds_and_it_is_kept(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    assert sidebar_width(page) == 260

    drag_edge(page, 360)
    assert abs(sidebar_width(page) - 360) <= 1
    drag_edge(page, 900)
    assert sidebar_width(page) == MAX_WIDTH
    drag_edge(page, 40)
    assert sidebar_width(page) == MIN_WIDTH
    page.locator(".sidebar-edge").focus()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    expect(page.locator(".sidebar-edge")).to_have_attribute("aria-valuenow", "232")

    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    assert sidebar_width(page) == 232
    shown.close()


def test_a_button_and_a_key_collapse_it_and_bring_it_back_kept_across_a_reload(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    hide = page.get_by_role("button", name="Hide the sidebar")

    hide.click()
    expect(page.locator(".sidebar")).to_be_hidden()
    expect(page.get_by_role("button", name="Show the sidebar")).to_have_attribute(
        "aria-pressed", "true"
    )
    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    expect(page.locator(".sidebar")).to_be_hidden()
    page.keyboard.press("Alt+Backslash")
    expect(page.locator(".sidebar")).to_be_visible()
    page.reload()
    expect(page.locator(".sidebar")).to_be_visible()
    assert page.evaluate("localStorage.getItem('qoqpit.sidebarCollapsed')") == "false"
    shown.close()


def test_in_a_narrow_window_it_takes_the_screen_until_something_else_is_shown_then_opens_over_it(
    browser: Browser, kernel: Served
) -> None:
    kernel.call("kernel.sessions.create", PARAMS | {"name": "Plan the trip"})
    shown = opened(browser, kernel, width=560)
    page = shown.page
    sidebar = page.locator(".sidebar")
    whole = {"x": 0, "y": 0, "width": 560, "height": 760}
    expect(sidebar).to_be_visible()
    assert sidebar.evaluate("(node) => getComputedStyle(node).position") == "fixed"
    found = sidebar.evaluate("(node) => node.getBoundingClientRect().toJSON()")
    assert {key: found[key] for key in whole} == whole
    expect(page.locator(".side-top .sidebar-toggle")).to_be_hidden()
    page.keyboard.press("Escape")
    page.keyboard.press("Alt+Backslash")
    expect(sidebar).to_be_visible()

    shown.row("Plan the trip").locator(".row-main").click()
    expect(page.locator("#title")).to_have_text("Plan the trip")
    expect(sidebar).to_be_hidden()
    main = page.locator(".main")
    assert main.evaluate("(node) => node.getBoundingClientRect().width") == 560

    page.get_by_role("button", name="Show the sidebar").click()
    expect(sidebar).to_be_visible()
    assert sidebar.evaluate("(node) => node.getBoundingClientRect().width") == 560
    page.keyboard.press("Escape")
    expect(sidebar).to_be_hidden()
    page.get_by_role("button", name="Show the sidebar").click()
    page.locator(".side-top").get_by_role("button", name="Hide the sidebar").click()
    expect(sidebar).to_be_hidden()
    assert page.evaluate("localStorage.getItem('qoqpit.sidebarCollapsed')") is None

    page.set_viewport_size({"width": 1200, "height": 760})
    expect(sidebar).to_be_visible()
    assert sidebar.evaluate("(node) => getComputedStyle(node).position") == "relative"
    shown.close()


@pytest.mark.parametrize("used", [50, 95])
def test_the_indicators_show_above_settings_with_a_warning_in_words_and_can_be_hidden(
    browser: Browser, kernel: Served, local: MeasuredPlace, used: int
) -> None:
    local.set(used=used)
    shown = opened(browser, kernel)
    page = shown.page
    lines = page.locator("#indicators .indicator")
    expect(lines).to_have_count(5)
    labels = lines.locator(".indicator-label")
    expect(labels).to_have_text(["Disk", "Memory", "CPU", "Queue", "Spent · Today"])
    expect(lines.nth(4).locator(".indicator-value")).to_have_text("$0.00")
    assert lines.nth(4).locator(".indicator-bar").count() == 0
    queue = page.locator('.indicator[data-id="queue.waiting"]')
    expect(queue).to_have_attribute("data-level", "warning")
    expect(queue.locator(".indicator-value")).to_have_css("color", "rgb(181, 71, 8)")
    expect(queue.locator(".indicator-fill")).to_have_css("background-color", "rgb(181, 71, 8)")
    expect(queue.locator(".indicator-meaning")).to_have_text("Nearly full, new jobs wait")
    expect(queue).to_have_attribute(
        "title", "Nearly full, new jobs wait. 38 jobs wait, of at most 40."
    )
    fill = queue.locator(".indicator-fill")
    assert fill.evaluate("(node) => node.style.width") == "95%"
    disk = page.locator('.indicator[data-id="place-state.disk"]')
    detail = (
        f"The disk of this computer where sessions start (/workspaces): {used:.1f} GB used of "
        f"100 GB, {100 - used:.1f} GB free."
    )
    warning = "Nearly full, 5.0 GB free" if used == 95 else None
    expect(disk).to_have_attribute("title", f"{warning}. {detail}" if warning else detail)
    expect(disk).to_have_attribute("data-level", "warning" if warning else "normal")
    memory = page.locator('.indicator[data-id="place-state.memory"]')
    expect(memory.locator(".indicator-value")).to_have_text("25%")
    expect(memory).to_have_attribute(
        "title", "The memory of this computer: 4.0 GB in use of 16.0 GB, 12.0 GB available."
    )
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    sign = page.locator("#problems")
    lost = "Fake place cannot be reached: the network is down"
    full = f"This computer: disk nearly full, 5.0 GB free: {detail}"
    count = "2 problems" if warning else "1 problem"
    lines_shown = f"{lost}\n{full}" if warning else lost
    expect(sign).to_have_attribute("title", f"{count}, click to open Settings:\n{lines_shown}")

    kernel.call("kernel.plugins.disable", {"id": "place-state"})
    expect(labels).to_have_text(["Queue", "Spent · Today"])
    expect(sign).to_have_attribute("title", f"1 problem, click to open Settings:\n{lost}")
    kernel.call("kernel.plugins.enable", {"id": "place-state"})
    expect(labels).to_have_text(["Disk", "Memory", "CPU", "Queue", "Spent · Today"])
    for name in ("sidebarDisk", "sidebarMemory", "sidebarCpu"):
        kernel.call("kernel.settings.set", {"key": f"place-state.{name}", "value": False})
    expect(labels).to_have_text(["Queue", "Spent · Today"])
    kernel.call("kernel.settings.set", {"key": "kernel.spendingPeriod", "value": "week"})
    expect(labels).to_have_text(["Queue", "Spent · 7 days"])
    shown.close()


def test_the_warning_sign_lists_the_problems_and_opens_settings_where_the_first_is(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    sign = page.locator("#problems")

    expect(sign).to_be_visible()
    expect(sign).to_have_attribute(
        "title",
        "1 problem, click to open Settings:\nFake place cannot be reached: the network is down",
    )
    sign.click()
    expect(page.locator("#settings")).to_be_visible()
    expect(page.locator("#settings-page-title")).to_have_text("Plugins")

    page.locator("#settings-close").click()
    kernel.run(lambda: reached(kernel))
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(sign).to_be_hidden()
    shown.close()


async def reached(kernel: Served) -> None:
    assert kernel.kernel is not None
    kernel.kernel.place_changed("fake", PlaceState(reachable=True))


def test_update_shows_for_newer_files_refuses_while_a_message_is_written_and_reloads_on_press(
    browser: Browser, kernel: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    version = {"now": "first"}
    monkeypatch.setattr(status_methods, "page_version", lambda _folder: version["now"])
    kernel.call("kernel.sessions.create", PARAMS | {"name": "Plan the trip"})
    shown = opened(browser, kernel)
    page = shown.page
    update = page.locator("#update-page")
    shown.row("Plan the trip").locator(".row-main").click()
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(update).to_be_hidden()

    version["now"] = "second"
    page.evaluate(
        "window.beforeUpdate = true; document.dispatchEvent(new Event('visibilitychange'))"
    )
    expect(update).to_be_visible()
    expect(update).to_be_enabled()
    page.locator("#chat textarea").fill("Half a thought")
    expect(update).to_be_disabled()
    expect(page.locator("#update-reason")).to_have_text("Send or clear the message to update")
    page.locator("#chat textarea").fill("")
    expect(update).to_be_enabled()
    expect(page.locator("#update-reason")).to_be_hidden()
    assert page.evaluate("window.beforeUpdate") is True

    update.click()
    page.wait_for_function("window.beforeUpdate === undefined")
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(update).to_be_hidden()
    shown.close()


def test_update_names_why_it_is_off(browser: Browser) -> None:
    with modules(browser) as page:
        reasons: list[Any] = page.evaluate(
            """async () => {
                const status = await import('/sidebar-status.js');
                const { updateRefusal, problemPage, problemLines } = status;
                const off = { writing: false, sending: false, talking: false };
                const problems = [
                    { title: 'A', reason: 'why', page: 'ssh' },
                    { title: 'B', page: 'x' },
                ];
                return [
                    updateRefusal(off),
                    updateRefusal({ ...off, writing: true }),
                    updateRefusal({ ...off, writing: true, sending: true }),
                    updateRefusal({ writing: true, sending: true, talking: true }),
                    problemLines(problems),
                    problemPage(problems, ['kernel', 'plugins', 'ssh']),
                    problemPage(problems, ['kernel', 'plugins']),
                    problemPage([], ['kernel', 'plugins']),
                ];
            }"""
        )

    assert reasons == [
        None,
        "Send or clear the message to update",
        "Wait until the message is sent to update",
        "Leave the voice conversation to update",
        "A: why\nB",
        "ssh",
        "plugins",
        "plugins",
    ]

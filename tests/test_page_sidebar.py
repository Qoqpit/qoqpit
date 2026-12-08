"""The sidebar's frame and status in a browser against a kernel with the fake harness: its
edge drags its width within its bounds, a button and a key collapse it and bring it back,
both kept across a reload; in a narrow window it starts collapsed and opens over the
content; above Settings the indicators, a plugin's among them, with a warning in words; the
warning sign by Settings opens Settings; and Update reloads only on a press, refusing while
a message is being written."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel import indicators, status_methods
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.indicators import INDICATORS, Indicator
from qoqpit.kernel.machine_figures import DiskReading
from qoqpit.kernel.places import PlaceState
from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules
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


async def with_queue_and_a_lost_place(kernel: Kernel) -> None:
    kernel.contributions.add(INDICATORS, "queue", Queue())
    kernel.place_changed("fake", PlaceState(reachable=False, reason="the network is down"))


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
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


def test_in_a_narrow_window_it_starts_collapsed_and_opens_over_the_content(
    browser: Browser, kernel: Served
) -> None:
    kernel.call("kernel.sessions.create", PARAMS | {"name": "Plan the trip"})
    shown = opened(browser, kernel, width=560)
    page = shown.page
    main = page.locator(".main")
    expect(page.locator(".sidebar")).to_be_hidden()
    assert main.evaluate("(node) => node.getBoundingClientRect().width") == 560

    page.get_by_role("button", name="Show the sidebar").click()
    expect(page.locator(".sidebar")).to_be_visible()
    expect(page.locator(".sidebar-backdrop")).to_be_visible()
    assert main.evaluate("(node) => node.getBoundingClientRect().width") == 560
    assert page.locator(".sidebar").evaluate("(node) => getComputedStyle(node).position") == "fixed"
    page.keyboard.press("Escape")
    expect(page.locator(".sidebar")).to_be_hidden()

    page.get_by_role("button", name="Show the sidebar").click()
    page.locator(".sidebar-backdrop").click(position={"x": 540, "y": 400})
    expect(page.locator(".sidebar")).to_be_hidden()

    page.get_by_role("button", name="Show the sidebar").click()
    shown.row("Plan the trip").locator(".row-main").click()
    expect(page.locator("#title")).to_have_text("Plan the trip")
    expect(page.locator(".sidebar")).to_be_hidden()
    assert page.evaluate("localStorage.getItem('qoqpit.sidebarCollapsed')") is None

    page.set_viewport_size({"width": 1200, "height": 760})
    expect(page.locator(".sidebar")).to_be_visible()
    expect(page.locator(".sidebar-backdrop")).to_be_hidden()
    shown.close()


@pytest.mark.parametrize("used", [50, 95])
def test_the_indicators_show_above_settings_with_a_warning_in_words_and_can_be_hidden(
    browser: Browser, kernel: Served, monkeypatch: pytest.MonkeyPatch, used: int
) -> None:
    gb = 10**9
    reading = DiskReading(total=100 * gb, used=used * gb, free=(100 - used) * gb)
    monkeypatch.setattr(indicators, "read_disk", lambda _folder: reading)
    shown = opened(browser, kernel)
    page = shown.page
    lines = page.locator("#indicators .indicator")
    expect(lines).to_have_count(4)
    labels = lines.locator(".indicator-label")
    expect(labels).to_have_text(["Disk", "Memory", "Spent · Today", "Queue"])
    expect(lines.nth(2).locator(".indicator-value")).to_have_text("$0.00")
    assert lines.nth(2).locator(".indicator-bar").count() == 0
    queue = page.locator('.indicator[data-id="queue.waiting"]')
    expect(queue).to_have_attribute("data-level", "warning")
    expect(queue.locator(".indicator-meaning")).to_have_text("Nearly full, new jobs wait")
    expect(queue).to_have_attribute(
        "title", "Nearly full, new jobs wait. 38 jobs wait, of at most 40."
    )
    fill = queue.locator(".indicator-fill")
    assert fill.evaluate("(node) => node.style.width") == "95%"
    disk = page.locator('.indicator[data-id="kernel.disk"]')
    detail = (
        f"The disk of the kernel's computer, where its data is kept: {used:.1f} GB used of 100 GB, "
        f"{100 - used:.1f} GB free."
    )
    warning = "Nearly full, 5.0 GB free. " if used == 95 else ""
    expect(disk).to_have_attribute("title", warning + detail)

    for name in ("sidebarDisk", "sidebarMemory"):
        kernel.call("kernel.settings.set", {"key": f"kernel.{name}", "value": False})
    expect(labels).to_have_text(["Spent · Today", "Queue"])
    kernel.call("kernel.settings.set", {"key": "kernel.spendingPeriod", "value": "week"})
    expect(labels).to_have_text(["Spent · 7 days", "Queue"])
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

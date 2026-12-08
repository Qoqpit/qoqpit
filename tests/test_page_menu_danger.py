"""A menu's dangerous row, such as End… in a session's row menu, in a browser against a
kernel with the fake harness: its words read on the menu in the light and the dark theme, at
rest, under the pointer and focused."""

from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served

CONTRAST = """(row) => {
    const rgb = (text) => text.match(/[\\d.]+/g).map(Number);
    const light = (colour) => {
        const [r, g, b] = colour.slice(0, 3).map((value) => {
            const s = value / 255;
            return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const style = getComputedStyle(row);
    const menu = rgb(getComputedStyle(row.closest('[role="menu"]')).backgroundColor);
    const own = rgb(style.backgroundColor);
    const alpha = own[3] ?? 1;
    const ground = menu.slice(0, 3).map((value, i) => own[i] * alpha + value * (1 - alpha));
    const [a, b] = [light(rgb(style.color)), light(ground)];
    return Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 10) / 10;
}"""


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        params = {"harness": "fake", "place": "fake", "folder": "/w", "name": "Reviewer"}
        serving.call("kernel.sessions.create", params)
        yield serving


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_end_in_a_rows_menu_reads_at_rest_under_the_pointer_and_focused(
    browser: Browser, kernel: Served, scheme: Literal["light", "dark"]
) -> None:
    opened = Opened(browser.new_context(color_scheme=scheme), kernel.address)
    page = opened.page
    opened.row("Reviewer").click(button="right")
    end = page.get_by_role("menuitem", name="End…")
    expect(end).to_be_visible()
    page.mouse.move(1, 1)
    rest = end.evaluate(CONTRAST)
    end.hover()
    pointed = end.evaluate(CONTRAST)
    page.mouse.move(1, 1)
    page.keyboard.press("ArrowUp")
    expect(end).to_be_focused()
    focused = end.evaluate(CONTRAST)
    assert opened.console == []
    opened.close()

    assert min(rest, pointed, focused) >= 4.5, (rest, pointed, focused)

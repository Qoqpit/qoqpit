"""The plugins' screens beside a session's real terminal and chat: the guide's example
plugin's tab and view against a kernel whose harness runs a shell in a real tmux on the
test's own socket."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from tests.head import view_button
from tests.kernel import free_port
from tests.page import Served, served
from tests.places import own_tmux
from tests.plugin_folders import write_guide_examples
from tests.test_page_terminal import open_terminal, screen, settled_size, shell, start
from tests.test_settings_page import row, show


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with own_tmux(tmp_path / "data") as socket:
        data = socket.parents[2]
        write_guide_examples(data / "plugins")
        with served(data, free_port(), shell()) as serving:
            yield serving


def test_a_screen_beside_the_terminal_leaves_it_working_and_follows_the_text_size(
    browser: Browser, kernel: Served, tmp_path: Path
) -> None:
    session = start(kernel, tmp_path / "work")
    opened = open_terminal(browser, kernel.address)
    page = opened.page
    views = page.locator("#views").get_by_role("button")
    expect(views).to_have_count(5)
    names = views.evaluate_all("(buttons) => buttons.map((button) => button.ariaLabel)")
    assert names == ["Terminal", "Chat", "Chat and terminal", "Chat and note", "Details"]
    page.locator("#chat .chat-text").fill("Draft beside the screens")
    before = settled_size(kernel, session["terminal"], changed_from=(80, 24))

    view_button(page, "Details").click()
    details = page.frame_locator(".screen-view:visible iframe")
    expect(details.locator("#folder")).to_have_text(str(tmp_path / "work"))
    expect(page.locator("#terminal")).to_be_hidden()
    expect(page.locator("#chat")).to_be_hidden()

    page.locator(".screen-tab", has_text="Overview").click()
    expect(page.locator("#title")).to_have_text("Overview")
    expect(page.locator("#workspace")).to_be_hidden()
    expect(page.locator("#views")).to_be_hidden()
    overview = page.frame_locator("#screen iframe:visible")
    overview.get_by_role("button", name="Shell:").click()
    expect(page.locator("#title")).to_have_text("Shell")
    expect(view_button(page, "Details")).to_have_attribute("aria-pressed", "true")
    assert settled_size(kernel, session["terminal"]) == before

    view_button(page, "Chat and terminal").click()
    page.locator("#terminal .xterm").click()
    page.keyboard.type("echo back-$((2+3))")
    page.keyboard.press("Enter")
    screen(page).to_contain_text("back-5")
    expect(page.locator("#chat .chat-text")).to_have_value("Draft beside the screens")

    show(page, "General")
    row(page, "kernel.textSize").get_by_role("combobox").select_option("18 px")
    page.keyboard.press("Escape")
    larger = settled_size(kernel, session["terminal"], changed_from=before)
    view_button(page, "Details").click()
    expect(details.locator("body")).to_have_css("font-size", "18px")
    view_button(page, "Terminal").click()
    screen(page).to_contain_text("back-5")
    assert larger[0] < before[0]
    assert opened.errors == []
    assert opened.console == []
    opened.close()

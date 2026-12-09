"""The terminal view in a browser, against a kernel whose harness declares a terminal and
runs a shell in the local place, a real tmux on the test's own socket."""

import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel.harnesses import Capabilities
from qoqpit.testing.fake_harness import FakeHarness
from tests.head import expect_view, view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.places import own_tmux
from tests.test_settings_page import row, show

SECOND = 1000
POLISH = "zażółć gęślą jaźń ZAŻÓŁĆ"


STARTUP = (
    "printf 'Start in this folder?\\n  1) Yes, start\\n  2) No, exit\\nChoose: '; read choice; "
    "[ \"$choice\" = 1 ] || exit 1; printf 'Started.\\n'; exec sh"
)
"""A stand-in for a harness's question at start-up, whose answer changes nothing."""


def shell(program: tuple[str, ...] = ("sh", "-c", "exec sh")) -> FakeHarness:
    """A harness that declares a terminal, whose agent is a shell; the arguments the
    harness adds go to `sh -c` as its positional ones."""
    capabilities = Capabilities(terminal=True, resume=True, reports_state=True)
    harness = FakeHarness(id="shell", name="Shell", capabilities=capabilities)
    harness.program = list(program)
    return harness


@pytest.fixture
def data(tmp_path: Path) -> Iterator[Path]:
    with own_tmux(tmp_path / "data") as socket:
        yield socket.parents[2]


@pytest.fixture
def kernel(data: Path) -> Iterator[Served]:
    with served(data, free_port(), shell()) as serving:
        yield serving


def start(kernel: Served, folder: Path) -> dict[str, Any]:
    folder.mkdir(exist_ok=True)
    params = {"harness": "shell", "place": "local", "folder": str(folder), "name": "Shell"}
    session: dict[str, Any] = kernel.call("kernel.sessions.create", params)
    return session


def open_terminal(browser: Browser, address: str, view: str = "Chat and terminal") -> Opened:
    opened = Opened(browser.new_context(viewport={"width": 1200, "height": 700}), address)
    opened.row("Shell").locator(".row-main").click()
    view_button(opened.page, view).click()
    expect(opened.page.locator("#terminal .xterm-rows")).to_contain_text("$")
    return opened


def screen(page: Page) -> Any:
    return expect(page.locator("#terminal .xterm-rows"))


def cell(page: Page, text: str) -> Locator:
    """The run of cells drawn in one style that shows `text` alone."""
    return page.locator("#terminal .xterm-rows").get_by_text(text, exact=True)


def size(kernel: Served, name: str) -> tuple[int, int]:
    for terminal in kernel.call("kernel.terminals.list")["terminals"]:
        if terminal["name"] == name:
            return terminal["width"], terminal["height"]
    raise AssertionError(name)


def settled_size(kernel: Served, name: str, changed_from: tuple[int, int] | None = None) -> Any:
    """The terminal's size once it has stayed the same for a moment, and differs from
    `changed_from` when given."""
    deadline, last, steady = time.monotonic() + 5, None, 0
    while time.monotonic() < deadline:
        now = size(kernel, name)
        steady = steady + 1 if now == last else 0
        last = now
        if steady >= 3 and now != changed_from:
            return now
        time.sleep(0.1)
    raise AssertionError(f"{name} stayed {last}")


def test_a_command_typed_in_the_view_runs_and_polish_letters_come_back_unchanged(
    browser: Browser, kernel: Served, tmp_path: Path
) -> None:
    session = start(kernel, tmp_path / "work")
    opened = open_terminal(browser, kernel.address)
    page = opened.page

    page.locator("#terminal .xterm").click()
    page.keyboard.type(f"printf '%s|%s\\n' '{POLISH}' \"$((6*7))\"")
    page.keyboard.press("Enter")

    screen(page).to_contain_text(f"{POLISH}|42")
    page.keyboard.type("echo dropped-$((1+1))")
    screen(page).to_contain_text("dropped-$((1+1))")
    page.keyboard.press("Control+C")
    screen(page).to_contain_text("^C")
    page.keyboard.type("echo kept-$((1+2))")
    page.keyboard.press("Enter")
    screen(page).to_contain_text("kept-3")
    screen(page).not_to_contain_text("dropped-2")
    assert kernel.call("kernel.terminals.list")["terminals"][0]["name"] == session["terminal"]

    origin = kernel.address.rstrip("/")
    api = {f"{origin}/api/v1", f"ws://{origin.removeprefix('http://')}/api/v1/ws"}
    static = {url for url in opened.requests if url.startswith(f"{origin}/") and "/api/" not in url}
    assert set(opened.requests) - static <= api
    assert opened.console == []
    opened.close()


def test_two_windows_show_the_one_terminal_and_either_types_into_it(
    browser: Browser, kernel: Served, tmp_path: Path
) -> None:
    start(kernel, tmp_path / "work")
    first = open_terminal(browser, kernel.address)
    second = open_terminal(browser, kernel.address)

    first.page.locator("#terminal .xterm").click()
    first.page.keyboard.type("echo one-$((1+1))")
    first.page.keyboard.press("Enter")
    second.page.locator("#terminal .xterm").click()
    second.page.keyboard.type("echo two-$((2+2))")
    second.page.keyboard.press("Enter")

    for opened in (first, second):
        screen(opened.page).to_contain_text("one-2")
        screen(opened.page).to_contain_text("two-4")
    assert len(kernel.call("kernel.terminals.list")["terminals"]) == 1
    first.close()
    second.close()


def test_a_hidden_view_leaves_the_size_alone_and_fits_it_when_shown_again(
    browser: Browser, kernel: Served, tmp_path: Path
) -> None:
    name = start(kernel, tmp_path / "work")["terminal"]
    opened = open_terminal(browser, kernel.address)
    page = opened.page
    beside = settled_size(kernel, name, changed_from=(80, 24))

    view_button(page, "Chat").click()
    expect(page.locator("#terminal")).to_be_hidden()
    page.set_viewport_size({"width": 700, "height": 500})
    page.wait_for_timeout(500)
    hidden = size(kernel, name)

    view_button(page, "Terminal").click()
    alone = settled_size(kernel, name, changed_from=beside)

    assert hidden == beside
    assert alone[1] < beside[1]
    page.reload()
    expect_view(page, "Terminal")
    expect(page.locator("#chat")).to_be_hidden()
    opened.close()


def test_after_the_kernel_restarts_the_view_reconnects_and_shows_the_current_screen(
    browser: Browser, data: Path, tmp_path: Path
) -> None:
    port = free_port()
    with served(data, port, shell()) as first:
        name = start(first, tmp_path / "work")["terminal"]
        opened = open_terminal(browser, first.address)
        page = opened.page
        page.locator("#terminal .xterm").click()
        page.keyboard.type("echo before-$((1+1))")
        page.keyboard.press("Enter")
        screen(page).to_contain_text("before-2")

    expect(page.locator(".terminal-notice")).to_have_text("Reconnecting…")
    tmux = shutil.which("tmux")
    assert tmux is not None
    keys = [tmux, "-S", "tmux.sock", "send-keys", "-t", f"={name}:", "echo away-$((40+2))", "Enter"]
    subprocess.run(keys, cwd=data / "plugin-data" / "local-place", check=True)

    with served(data, port, shell()):
        expect(page.locator(".terminal-notice")).to_be_hidden(timeout=5 * SECOND)
        screen(page).to_contain_text("away-42")
        screen(page).to_contain_text("before-2")
        page.keyboard.type("echo back-$((2+1))")
        page.keyboard.press("Enter")
        screen(page).to_contain_text("back-3")
    opened.close()


def test_an_ended_terminal_says_so_and_takes_no_input(
    browser: Browser, kernel: Served, tmp_path: Path
) -> None:
    session = start(kernel, tmp_path / "work")
    opened = open_terminal(browser, kernel.address, view="Terminal")
    page = opened.page

    kernel.call("kernel.sessions.end", {"id": session["id"]})

    expect(page.locator(".terminal-notice")).to_have_text("This terminal has ended.")
    expect(page.locator("#terminal .terminal-pane")).to_have_class("terminal-pane ended")
    opened.close()


ISOLATION = """() => {
    const spans = [...document.querySelectorAll('#terminal .xterm-rows span')];
    const chat = document.querySelector('#chat .chat-text');
    const last = (text) => spans.filter((span) => span.textContent === text).at(-1);
    const colour = (text) => (last(text) ? getComputedStyle(last(text)).color : null);
    const inline = [...document.styleSheets].filter((sheet) => sheet.ownerNode.tagName === 'STYLE');
    const selectors = inline.flatMap((sheet) => [...sheet.cssRules])
        .filter((rule) => rule instanceof CSSStyleRule)
        .flatMap((rule) => rule.selectorText.split(','));
    return {
        truecolor: colour('TRUE'),
        green: colour('GREEN'),
        unscoped: selectors.filter((selector) => !selector.trim().startsWith('.xterm')),
        styles: inline.length,
        markup: document.querySelectorAll('#terminal .xterm-rows b, #terminal .xterm-rows style')
            .length,
        body: getComputedStyle(document.body).backgroundColor,
        chat: [getComputedStyle(chat).color, getComputedStyle(chat).backgroundColor],
    };
}"""


def test_the_terminal_draws_its_colours_and_its_styles_stay_inside_it(
    browser: Browser, kernel: Served, tmp_path: Path
) -> None:
    start(kernel, tmp_path / "work")
    opened = open_terminal(browser, kernel.address)
    page = opened.page
    before = page.evaluate(ISOLATION)

    page.locator("#terminal .xterm").click()
    page.keyboard.type("printf '\\033[38;2;255;120;0mTRUE\\033[0m \\033[32mGREEN\\033[0m\\n'")
    page.keyboard.press("Enter")
    # The next command is typed once these cells are drawn: typed ahead, its echo would come
    # first and push the coloured words across the end of a row.
    expect(cell(page, "TRUE")).to_have_css("color", "rgb(255, 120, 0)")
    expect(cell(page, "GREEN")).to_have_css("color", "rgb(78, 154, 6)")
    page.keyboard.type("echo '<style>body{background:red}</style><b style=\"color:red\">x</b>'")
    page.keyboard.press("Enter")
    # Its output, then the next prompt: the echo of the command ends in a quote.
    screen(page).to_contain_text("x</b>$")
    after = page.evaluate(ISOLATION)

    assert (after["truecolor"], after["green"]) == ("rgb(255, 120, 0)", "rgb(78, 154, 6)")
    assert after["unscoped"] == []
    assert after["markup"] == 0
    assert (after["styles"], after["body"], after["chat"]) == (
        before["styles"],
        before["body"],
        before["chat"],
    )
    assert opened.console == []
    opened.close()


def test_a_question_at_start_up_is_answered_in_the_view_and_the_session_then_works(
    browser: Browser, data: Path, tmp_path: Path
) -> None:
    with served(data, free_port(), shell(("sh", "-c", STARTUP))) as kernel:
        start(kernel, tmp_path / "work")
        opened = Opened(browser.new_context(), kernel.address)
        page = opened.page
        opened.row("Shell").locator(".row-main").click()
        view_button(page, "Chat and terminal").click()
        screen(page).to_contain_text("Start in this folder?")

        page.locator("#terminal .xterm").click()
        page.keyboard.type("1")
        page.keyboard.press("Enter")
        screen(page).to_contain_text("Started.")
        page.keyboard.type("echo works-$((2+3))")
        page.keyboard.press("Enter")

        screen(page).to_contain_text("works-5")
        opened.close()


LOOKS = """() => ({
    surface: getComputedStyle(document.querySelector('#terminal .xterm-scrollable-element'))
        .backgroundColor,
    line: document.querySelector('#terminal .xterm-rows > div').getBoundingClientRect().height,
})"""


def test_theme_text_size_views_and_sessions_change_with_the_terminal_open(
    browser: Browser, kernel: Served, tmp_path: Path
) -> None:
    session = start(kernel, tmp_path / "first")
    first = session["terminal"]
    opened = open_terminal(browser, kernel.address)
    page = opened.page
    page.locator("#terminal .xterm").click()
    page.keyboard.type("echo first-$((1+1))")
    page.keyboard.press("Enter")
    screen(page).to_contain_text("first-2")
    light, before = page.evaluate(LOOKS), settled_size(kernel, first, changed_from=(80, 24))

    show(page, "General")
    row(page, "kernel.theme").get_by_role("radio", name="Dark").click()
    row(page, "kernel.textSize").get_by_role("combobox").select_option("18 px")
    expect(page.locator("html")).to_have_attribute("data-text-size", "18")
    page.keyboard.press("Escape")
    expect(page.locator("#settings")).to_be_hidden()
    dark, larger = page.evaluate(LOOKS), settled_size(kernel, first, changed_from=before)
    page.locator("#chat .chat-text").fill("Draft for the first")
    view_button(page, "Terminal").click()
    expect(page.locator("#chat")).to_be_hidden()
    view_button(page, "Chat and terminal").click()

    second = kernel.call(
        "kernel.sessions.create",
        {"harness": "shell", "place": "local", "folder": str(tmp_path / "first"), "name": "Other"},
    )
    page.click(f'.row[data-id="{second["id"]}"] .row-main')
    expect_view(page, "Chat")
    expect(page.locator("#terminal")).to_be_hidden()
    view_button(page, "Chat and terminal").click()
    other = settled_size(kernel, second["terminal"], changed_from=(80, 24))
    view_button(page, "Chat").click()
    expect(page.locator("#terminal")).to_be_hidden()
    expect(page.locator("#chat .chat-text")).to_have_value("")
    page.click(f'.row[data-id="{session["id"]}"] .row-main')

    screen(page).to_contain_text("first-2")
    expect_view(page, "Chat and terminal")
    expect(page.locator("#chat .chat-text")).to_have_value("Draft for the first")
    assert (light["surface"], dark["surface"]) == ("rgb(17, 20, 24)", "rgb(11, 13, 16)")
    assert dark["line"] > light["line"]
    assert larger[0] < before[0]
    assert settled_size(kernel, second["terminal"]) == other
    assert opened.console == []
    opened.close()

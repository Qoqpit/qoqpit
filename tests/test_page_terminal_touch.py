"""The terminal on a touch screen, in Chromium with a touch device at 390 by 844 pixels: the
row of keys under the terminal sends what a keyboard would, Ctrl holds for the next key,
Paste pastes as the program asked, and the row keeps the terminal's last line in sight; a
swipe scrolls the history at the finger's speed, or turns the program's wheel where it takes
the mouse, a tap gives the terminal the keyboard, a long press selects and offers Copy and
Select all; the page fits above the screen's keyboard and sends the terminal's smaller size.
A mouse and a keyboard see no row. A plain terminal on the fake place echoes what is sent."""

import time
from collections.abc import Callable, Iterator
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, CDPSession, FloatRect, Page, ViewportSize, expect

from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules

Scheme = Literal["light", "dark"]
PHONE: ViewportSize = {"width": 390, "height": 844}
PANE = ".terminal-pane:not([hidden])"
LABELS = ["Esc", "Tab", "Ctrl", "←", "↑", "↓", "→", "Enter", "Paste"]
NUMBERED = "".join(f"line {n:03}\r\n" for n in range(1, 201))
KEYBOARD = 344
STAND_IN_VIEWPORT = """(() => {
    // The screen's keyboard, as a phone's browser reports it: the visual viewport shrinks by
    // `window.keyboardCover` pixels while the layout keeps its height.
    const viewport = new EventTarget();
    window.keyboardCover = 0;
    Object.defineProperties(viewport, {
        height: { get: () => innerHeight - window.keyboardCover },
        width: { get: () => innerWidth },
        offsetTop: { get: () => 0 },
        scale: { get: () => 1 },
    });
    Object.defineProperty(window, 'visualViewport', { configurable: true, get: () => viewport });
})();"""
READ = "(await navigator.clipboard.readText())"
FLICK = """([x, y, by]) => {
    // A quick swipe down by `by` pixels, in steps of forty a frame apart, let go at full speed,
    // made in the page: a loaded machine stretches the test's round trips past the sampling.
    const screen = document.querySelector('.terminal-pane:not([hidden]) .xterm-screen');
    const point = (dy) => new Touch({ identifier: 1, target: screen, clientX: x, clientY: y + dy });
    const fire = (type, touches) =>
        screen.dispatchEvent(new TouchEvent(type, { touches, bubbles: true, cancelable: true }));
    const frame = (end = performance.now() + 16) => { while (performance.now() < end); };
    fire('touchstart', [point(0)]);
    for (let dy = 40; dy <= by; dy += 40) { frame(); fire('touchmove', [point(dy)]); }
    fire('touchend', []);
}"""
COVER = """(cover) => {
    window.keyboardCover = cover;
    visualViewport.dispatchEvent(new Event('resize'));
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


def received(kernel: Served, place: FakePlace, entry: dict[str, Any]) -> bytes:
    """All the fake terminal holds: what the test wrote and what the page sent, echoed."""

    async def read() -> bytes:
        return bytes(place.terminals_by_name[entry["terminal"]].screen)

    found: bytes = kernel.run(read)
    return found


def sends(
    kernel: Served, place: FakePlace, entry: dict[str, Any], act: Callable[[], None], wanted: bytes
) -> None:
    """`act` makes the page send exactly `wanted` to the terminal (a carriage return comes
    back from the fake terminal with a line feed)."""
    before = len(received(kernel, place, entry))
    act()
    deadline, got = time.monotonic() + 5, b""
    while time.monotonic() < deadline:
        got = received(kernel, place, entry)[before:]
        if len(got) >= len(wanted):
            break
        time.sleep(0.05)
    time.sleep(0.1)
    assert received(kernel, place, entry)[before:] == wanted


def terminal_on(
    browser: Browser,
    kernel: Served,
    place: FakePlace,
    scheme: Scheme = "light",
    *,
    touch: bool = True,
) -> tuple[Opened, dict[str, Any]]:
    entry = kernel.call("kernel.plainTerminals.start", {"place": "fake", "folder": "/w"})
    if touch:
        context = browser.new_context(
            viewport=PHONE, has_touch=True, is_mobile=True, color_scheme=scheme
        )
    else:
        context = browser.new_context(viewport={"width": 1100, "height": 600}, color_scheme=scheme)
    context.add_init_script(STAND_IN_VIEWPORT)
    opened = Opened(context, kernel.address)
    page = opened.page
    if touch:
        page.get_by_role("button", name="Show the sidebar").first.click()
    opened.row("Terminal 1").locator(".row-main").click()
    rows = page.locator(f"{PANE} .xterm-rows")
    expect(rows).to_be_visible()
    write(kernel, place, entry, "alpha beta gamma\r\n$ ")
    expect(rows).to_contain_text("alpha beta gamma")
    return opened, entry


def box(page: Page, selector: str) -> FloatRect:
    found = page.locator(selector).first.bounding_box()
    assert found is not None, selector
    return found


def focused_in_terminal(page: Page) -> bool:
    found: bool = page.evaluate(
        "() => document.activeElement?.classList.contains('xterm-helper-textarea') === true"
    )
    return found


def key(page: Page, name: str) -> Callable[[], None]:
    button = page.locator(f"{PANE} .terminal-keys").get_by_role("button", name=name, exact=True)
    return button.tap


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_row_of_keys_sends_what_a_keyboard_would_and_keeps_the_last_line_in_sight(
    browser: Browser, kernel: Served, place: FakePlace, scheme: Scheme
) -> None:
    opened, entry = terminal_on(browser, kernel, place, scheme)
    page = opened.page
    row = page.locator(f"{PANE} .terminal-keys")
    expect(row).to_be_visible()
    assert row.locator("button").all_inner_texts() == LABELS
    heights = row.locator("button").evaluate_all("(keys) => keys.map((k) => k.offsetHeight)")
    assert heights == [44] * len(LABELS)
    keys = box(page, f"{PANE} .terminal-keys")
    assert keys["x"] + keys["width"] <= PHONE["width"]
    last = box(page, f"{PANE} .xterm-rows > div:last-child")
    assert last["y"] + last["height"] <= keys["y"]

    for name, wanted in [
        ("Escape", b"\x1b"),
        ("Tab", b"\t"),
        ("Left arrow", b"\x1b[D"),
        ("Up arrow", b"\x1b[A"),
        ("Down arrow", b"\x1b[B"),
        ("Right arrow", b"\x1b[C"),
        ("Enter", b"\r\n"),
    ]:
        sends(kernel, place, entry, key(page, name), wanted)
    write(kernel, place, entry, "\x1b[?1h")
    page.wait_for_timeout(200)
    sends(kernel, place, entry, key(page, "Up arrow"), b"\x1bOA")
    write(kernel, place, entry, "\x1b[?1l")

    page.locator(f"{PANE} .xterm-screen").tap()
    assert focused_in_terminal(page)
    ctrl = row.get_by_role("button", name="Control, for the next key")
    ctrl.tap()
    expect(ctrl).to_have_attribute("aria-pressed", "true")
    assert focused_in_terminal(page)
    sends(kernel, place, entry, lambda: page.keyboard.type("c"), b"\x03")
    expect(ctrl).to_have_attribute("aria-pressed", "false")
    sends(kernel, place, entry, lambda: page.keyboard.type("c"), b"c")
    ctrl.tap()
    sends(kernel, place, entry, key(page, "Left arrow"), b"\x1b[1;5D")
    expect(ctrl).to_have_attribute("aria-pressed", "false")
    ctrl.tap()
    ctrl.tap()
    expect(ctrl).to_have_attribute("aria-pressed", "false")

    opened.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=kernel.address)
    page.evaluate("navigator.clipboard.writeText('echo pasted')")
    sends(kernel, place, entry, key(page, "Paste"), b"echo pasted")
    write(kernel, place, entry, "\x1b[?2004h")
    page.wait_for_timeout(200)
    sends(kernel, place, entry, key(page, "Paste"), b"\x1b[200~echo pasted\x1b[201~")
    assert focused_in_terminal(page)
    opened.close()


def test_a_mouse_and_a_keyboard_see_no_row_and_the_terminal_fills_its_pane(
    browser: Browser, kernel: Served, place: FakePlace
) -> None:
    opened, _ = terminal_on(browser, kernel, place, touch=False)
    page = opened.page
    expect(page.locator(f"{PANE} .terminal-keys")).to_be_hidden()
    screen, pane = box(page, f"{PANE} .terminal-screen"), box(page, PANE)
    assert screen["y"] + screen["height"] == pane["y"] + pane["height"]
    opened.close()


REFUSING = """navigator.clipboard.readText = () =>
    Promise.reject(new DOMException('Read permission denied.', 'NotAllowedError'));"""


def test_a_refused_paste_is_said_by_the_button(
    browser: Browser, kernel: Served, place: FakePlace
) -> None:
    opened, entry = terminal_on(browser, kernel, place)
    page = opened.page
    page.evaluate(f"() => {{ {REFUSING} }}")
    sends(kernel, place, entry, key(page, "Paste"), b"")
    expect(page.locator(".terminal-copied.refused")).to_contain_text(
        "The browser did not let the page paste"
    )
    opened.close()


def touch(cdp: CDPSession, kind: str, x: float = 0, y: float = 0) -> None:
    points = [] if kind == "touchEnd" else [{"x": x, "y": y}]
    cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})


def swipe(page: Page, cdp: CDPSession, at: tuple[float, float], by: float) -> None:
    """A finger down at `at`, moved `by` pixels, down when positive, slowly, in steps of ten
    pixels, and held still before it lets go."""
    x, y = at
    touch(cdp, "touchStart", x, y)
    for step in range(1, int(abs(by) // 10) + 1):
        touch(cdp, "touchMove", x, y + step * 10 * (1 if by > 0 else -1))
        page.wait_for_timeout(16)
    page.wait_for_timeout(250)
    touch(cdp, "touchEnd")


def first_line(page: Page) -> int:
    text: str = page.locator(f"{PANE} .xterm-rows > div").first.inner_text()
    return int(text.split()[1])


def line_height(page: Page) -> float:
    found: float = page.evaluate(
        f"""() => document.querySelector('{PANE} .xterm-screen').getBoundingClientRect().height
            / document.querySelectorAll('{PANE} .xterm-rows > div').length"""
    )
    return found


def test_a_swipe_scrolls_the_history_with_the_finger_and_a_tap_gives_the_keyboard(
    browser: Browser, kernel: Served, place: FakePlace
) -> None:
    opened, entry = terminal_on(browser, kernel, place)
    page = opened.page
    cdp = opened.context.new_cdp_session(page)
    write(kernel, place, entry, NUMBERED)
    expect(page.locator(f"{PANE} .xterm-rows")).to_contain_text("line 200")
    screen = box(page, f"{PANE} .xterm-screen")
    x, y = screen["x"] + screen["width"] / 2, screen["y"] + 150
    bottom, cell = first_line(page), line_height(page)
    page.evaluate("document.activeElement?.blur()")

    swipe(page, cdp, (x, y), 200)
    assert abs((bottom - first_line(page)) - 200 / cell) <= 1
    swipe(page, cdp, (x, y + 200), -200)
    assert first_line(page) == bottom
    assert not focused_in_terminal(page)

    page.evaluate(FLICK, [x, y, 160])
    page.wait_for_timeout(1500)
    assert bottom - first_line(page) > 160 / cell + 3

    touch(cdp, "touchStart", x, y)
    touch(cdp, "touchEnd")
    page.wait_for_function(
        "() => document.activeElement?.classList.contains('xterm-helper-textarea')"
    )
    opened.close()


def test_where_the_program_takes_the_mouse_a_swipe_turns_its_wheel(
    browser: Browser, kernel: Served, place: FakePlace
) -> None:
    opened, entry = terminal_on(browser, kernel, place)
    page = opened.page
    cdp = opened.context.new_cdp_session(page)
    screen = box(page, f"{PANE} .xterm-screen")
    x, y = screen["x"] + screen["width"] / 2, screen["y"] + 150
    lines = round(60 / line_height(page))

    write(kernel, place, entry, "\x1b[?1000h\x1b[?1006h")
    page.wait_for_timeout(200)
    before = len(received(kernel, place, entry))
    swipe(page, cdp, (x, y), 60)
    page.wait_for_timeout(300)
    sent = received(kernel, place, entry)[before:]
    assert abs(sent.count(b"\x1b[<64;") - lines) <= 1
    assert b"\x1b[<65;" not in sent
    before = len(received(kernel, place, entry))
    swipe(page, cdp, (x, y + 60), -60)
    page.wait_for_timeout(300)
    sent = received(kernel, place, entry)[before:]
    assert abs(sent.count(b"\x1b[<65;") - lines) <= 1

    write(kernel, place, entry, "\x1b[?1000l\x1b[?1006l\x1b[?1049h")
    page.wait_for_timeout(200)
    before = len(received(kernel, place, entry))
    swipe(page, cdp, (x, y), 60)
    page.wait_for_timeout(300)
    sent = received(kernel, place, entry)[before:]
    assert abs(sent.count(b"\x1b[A") - lines) <= 1
    opened.close()


def test_a_long_press_selects_a_line_and_offers_copy_and_select_all(
    browser: Browser, kernel: Served, place: FakePlace
) -> None:
    opened, entry = terminal_on(browser, kernel, place)
    page = opened.page
    opened.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=kernel.address)
    cdp = opened.context.new_cdp_session(page)
    write(kernel, place, entry, "\r\nsecond line\r\n")
    expect(page.locator(f"{PANE} .xterm-rows")).to_contain_text("second line")
    line = page.locator(f"{PANE} .xterm-rows > div", has_text="alpha beta gamma").bounding_box()
    assert line is not None
    x, y = line["x"] + 40, line["y"] + line["height"] / 2

    touch(cdp, "touchStart", x, y)
    page.wait_for_timeout(700)
    touch(cdp, "touchEnd")
    menu = page.get_by_role("toolbar", name="Selected text")
    expect(menu).to_be_visible()
    assert menu.locator("button").all_inner_texts() == ["Copy", "Select all"]
    shown = box(page, ".terminal-touch-menu")
    assert shown["x"] >= 0
    assert shown["x"] + shown["width"] <= PHONE["width"]
    assert shown["y"] + shown["height"] <= y
    expect(page.locator(f"{PANE} .xterm-selection div")).not_to_have_count(0)
    menu.get_by_role("button", name="Copy").tap()
    expect(page.locator(".terminal-copied")).to_have_text("Copied")
    assert page.evaluate("navigator.clipboard.readText()") == "alpha beta gamma"
    expect(menu).to_be_hidden()

    touch(cdp, "touchStart", x, y)
    page.wait_for_timeout(700)
    for step in range(1, 5):
        touch(cdp, "touchMove", x, y + step * line["height"] / 2)
    touch(cdp, "touchEnd")
    expect(menu).to_be_visible()
    menu.get_by_role("button", name="Copy").tap()
    page.wait_for_function(f"async () => {READ} === 'alpha beta gamma\\n$\\nsecond line'")

    touch(cdp, "touchStart", x, y + 2 * line["height"])
    page.wait_for_timeout(700)
    touch(cdp, "touchEnd")
    menu.get_by_role("button", name="Select all").tap()
    expect(menu).to_be_visible()
    menu.get_by_role("button", name="Copy").tap()
    page.wait_for_function(f"async () => /^alpha beta gamma\\n[\\s\\S]*second line/.test({READ})")
    opened.close()


def size(kernel: Served, name: str) -> tuple[int, int]:
    for terminal in kernel.call("kernel.terminals.list")["terminals"]:
        if terminal["name"] == name:
            return terminal["width"], terminal["height"]
    raise AssertionError(name)


def changed_size(kernel: Served, name: str, before: tuple[int, int]) -> tuple[int, int]:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        now = size(kernel, name)
        if now != before:
            return now
        time.sleep(0.1)
    raise AssertionError(f"{name} stayed {before}")


def test_with_the_screens_keyboard_open_the_terminal_and_the_message_field_stay_above_it(
    browser: Browser, kernel: Served, place: FakePlace
) -> None:
    opened, entry = terminal_on(browser, kernel, place)
    page = opened.page
    left = PHONE["height"] - KEYBOARD
    page.wait_for_timeout(300)
    full = size(kernel, entry["terminal"])

    page.evaluate(COVER, KEYBOARD)
    expect(page.locator("html")).to_have_class("screen-keyboard")
    keys = box(page, f"{PANE} .terminal-keys")
    assert keys["y"] + keys["height"] <= left
    last = box(page, f"{PANE} .xterm-rows > div:last-child")
    assert last["y"] + last["height"] <= keys["y"]
    smaller = changed_size(kernel, entry["terminal"], full)
    assert smaller[0] == full[0]
    assert smaller[1] < full[1]

    page.evaluate(COVER, 0)
    expect(page.locator("html")).not_to_have_class("screen-keyboard")
    assert changed_size(kernel, entry["terminal"], smaller) == full

    kernel.call(
        "kernel.sessions.create",
        {"harness": "fake", "place": "fake", "folder": "/work", "name": "Reviewer"},
    )
    page.get_by_role("button", name="Show the sidebar").first.click()
    opened.row("Reviewer").locator(".row-main").click()
    field = page.locator("#chat .chat-text")
    expect(field).to_be_visible()
    page.evaluate(COVER, KEYBOARD)
    expect(page.locator("html")).to_have_class("screen-keyboard")
    shown = box(page, "#chat .chat-compose")
    assert shown["y"] + shown["height"] <= left
    expect(field).to_be_in_viewport()
    opened.close()


@pytest.fixture
def unit(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_the_keys_the_finger_and_the_keyboard_follow_their_rules(unit: Page) -> None:
    result = unit.evaluate(
        """async () => {
            const keys = await import('/terminal-keys.js');
            const touch = await import('/terminal-touch.js');
            const fit = await import('/screen-keyboard.js');
            const ids = ['escape', 'tab', 'left', 'up', 'down', 'right', 'enter', 'paste'];
            const app = { application: true };
            const ctrl = { ctrl: true, application: true };
            const moved = [[0, 25], [5, -17], [3, 4]];
            const typed = ['c', 'C', 'a', 'z', '[', ' ', '?', '@', '1', 'ab', 'ż'];
            const at = (y, time) => ({ y, at: time });
            return {
                plain: ids.map((id) => keys.keyText(id)),
                application: ['up', 'left', 'tab'].map((id) => keys.keyText(id, app)),
                ctrl: ['up', 'right', 'escape', 'enter'].map((id) => keys.keyText(id, ctrl)),
                controlled: typed.map(keys.controlled),
                moved: moved.map(([rest, delta]) => touch.linesMoved(rest, delta, 10)),
                speed: [
                    touch.speedOf([at(0, 0), at(50, 50), at(100, 100)], 100),
                    touch.speedOf([at(0, 0), at(50, 50)], 300),
                    touch.speedOf([at(0, 0)], 0),
                ],
                flung: [
                    touch.flung(1, 16) !== null,
                    touch.flung(0.021, 50),
                    touch.flung(-1, 16).distance,
                ],
                left: [
                    fit.pageLeft({ height: 500, offsetTop: 0, scale: 1 }, 844),
                    fit.pageLeft({ height: 500, offsetTop: 120.4, scale: 1 }, 844),
                    fit.pageLeft({ height: 844, offsetTop: 0, scale: 1 }, 844),
                    fit.pageLeft({ height: 400, offsetTop: 0, scale: 2 }, 844),
                    fit.pageLeft(null, 844),
                ],
            };
        }"""
    )

    assert result == {
        "plain": ["\x1b", "\t", "\x1b[D", "\x1b[A", "\x1b[B", "\x1b[C", "\r", None],
        "application": ["\x1bOA", "\x1bOD", "\t"],
        "ctrl": ["\x1b[1;5A", "\x1b[1;5C", "\x1b", "\r"],
        "controlled": [
            *["\x03", "\x03", "\x01", "\x1a", "\x1b", "\x00", "\x7f", "\x00"],
            *[None, None, None],
        ],
        "moved": [{"lines": 2, "rest": 5}, {"lines": -1, "rest": -2}, {"lines": 0, "rest": 7}],
        "speed": [1, 0, 0],
        "flung": [True, None, -16],
        "left": [
            {"height": 500, "top": 0},
            {"height": 500, "top": 120},
            None,
            None,
            None,
        ],
    }

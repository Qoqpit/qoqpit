"""Following a chat's end in a browser against a kernel with the fake harness: content that
grows after the page scrolled to the end keeps the list there, and a scroll the reader makes
leaves it alone until Go to the latest."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness, Says, Takes
from tests import chat_script
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import at_end, choose, create, list_metrics, play

GROWN = 400
"""How much taller the content grows, as a picture that loads late makes a message: far more
than the 24 px within which the list counts as at its end."""

GROW = """(list, height) => {
    const bodies = list.querySelectorAll('.chat-items .msg-body');
    const picture = document.createElement('div');
    picture.style.height = `${height}px`;
    bodies[bodies.length - 1].append(picture);
}"""
"""Makes the newest message taller, as a picture that loads late."""

GROW_ON_SCROLL = f"""(list, height) => {{
    window.grew = false;
    document.addEventListener('scroll', function grow(event) {{
        if (event.target !== list) return;
        document.removeEventListener('scroll', grow, true);
        ({GROW})(list, height);
        window.grew = true;
    }}, true);
}}"""
"""Makes the newest message taller on the list's next scroll, before the chat's own listener
reads the event: content that grew between a scroll and its event."""

SETTLED = """(list) => new Promise((resolve) => {
    let last = list.scrollTop;
    let still = 0;
    const step = () => {
        still = list.scrollTop === last ? still + 1 : 0;
        last = list.scrollTop;
        if (still >= 5) resolve(last);
        else requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
})"""
"""The list's place once a scroll, smooth or not, has stood still for five frames."""


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(), kernel.address)
    yield opened
    opened.close()


def frames(page: Page) -> None:
    """Wait two frames, after which the page has answered any change of size."""
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")


def open_long(page: Page, kernel: Served, name: str) -> str:
    id = create(kernel, name)
    play(kernel, id, *chat_script.long_steps(20))
    choose(page, name)
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Answer 19: the part is fine.")
    assert at_end(page)
    return id


def touch_up(page: Page) -> None:
    """Drag a finger 400 px down the list, which scrolls it up."""
    box = page.locator(".chat-list").bounding_box()
    assert box is not None
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2 - 200
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 1})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for step in range(1, 11):
        moved = [{"x": x, "y": y + 40 * step}]
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": moved})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": False})
    cdp.detach()


def test_content_that_grows_after_the_page_scrolled_keeps_the_chat_at_its_end(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = open_long(page, kernel, "Grows")
    chat = page.locator(".chat-list")
    newest = page.locator(".msg.agent .msg-body").last

    chat.evaluate(GROW_ON_SCROLL, GROWN)
    play(kernel, id, Takes("More"), Says("Grown.", chat_script.usage("g1")))
    expect(newest).to_have_text("Grown.")
    page.wait_for_function("() => window.grew")
    frames(page)
    assert at_end(page)
    expect(page.locator(".chat-latest")).to_be_hidden()

    chat.evaluate(GROW, GROWN)
    frames(page)
    assert at_end(page)

    play(kernel, id, Says("Still following.", chat_script.usage("g1")))
    expect(newest).to_have_text("Still following.")
    frames(page)
    assert at_end(page)


def test_a_scroll_the_reader_makes_is_left_alone_until_go_to_the_latest(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = open_long(page, kernel, "Reads")
    chat = page.locator(".chat-list")
    latest = page.locator(".chat-latest")
    newest = page.locator(".msg.agent .msg-body").last

    def wheel() -> None:
        chat.hover()
        page.mouse.wheel(0, -600)

    def keyboard() -> None:
        chat.focus()
        page.keyboard.press("PageUp")

    readers: dict[str, Callable[[], None]] = {
        "wheel": wheel,
        "touch": lambda: touch_up(page),
        "keyboard": keyboard,
        "bar": lambda: chat.evaluate("(list) => { list.scrollTop -= 600; }"),
    }
    for turn, (way, scroll) in enumerate(readers.items()):
        # Content that grows in the very scroll the reader makes leaves it the reader's.
        chat.evaluate(GROW_ON_SCROLL, GROWN)
        scroll()
        page.wait_for_function("() => window.grew")
        before = chat.evaluate(SETTLED)
        assert not at_end(page), way

        chat.evaluate(GROW, GROWN)
        play(kernel, id, Says(f"Not followed {turn}.", chat_script.usage("g1")))
        expect(newest).to_have_text(f"Not followed {turn}.")
        frames(page)
        assert list_metrics(page)["top"] == before, way
        expect(latest).to_be_visible()

        latest.click()
        expect(latest).to_be_hidden()
        assert at_end(page), way
        chat.evaluate(GROW, GROWN)
        frames(page)
        assert at_end(page), way

"""The actions for text selected in the chat, in a browser against a kernel with the fake
harness and a scripted conversation: the bar shown beside a mouse or a keyboard selection,
inside the chat and off the selection, following it as the chat scrolls, in both themes
and at a narrow width; gone when the selection is cleared, on Esc, on a click elsewhere
and when the session changes; none in the message field, the terminal or across the
page's controls; reached with Tab, named for a screen reader; and Copy, which hands on the
text as seen, code exact, without times, and says when the browser refuses it."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, ViewportSize, expect

from qoqpit.testing.fake_harness import CAPABILITIES, FakeHarness, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests import chat_script
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served

Scheme = Literal["light", "dark"]
SPEECH = Path(__file__).with_name("voice_stand_ins.js")
NEW = {"harness": "fake", "place": "fake", "folder": "/work"}
WIDE: ViewportSize = {"width": 1100, "height": 560}
NARROW: ViewportSize = {"width": 600, "height": 640}
REFUSING = """navigator.clipboard.writeText = () =>
    Promise.reject(new DOMException('Write permission denied.', 'NotAllowedError'));"""
# The text of `root` as its text nodes hold it, and the node and offset of a place in it.
TEXT = """
    const nodes = [];
    let seen = '';
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        nodes.push([walker.currentNode, seen.length]);
        seen += walker.currentNode.data;
    }
    const point = (offset) => {
        const [node, start] = nodes.findLast(([, start]) => start <= offset);
        return [node, offset - start];
    };
"""
POINTS = f"""(root, [from, to]) => {{
    {TEXT}
    const box = (offset) => {{
        const [node, at] = point(offset);
        const range = document.createRange();
        range.setStart(node, at);
        range.setEnd(node, at + 1);
        return range.getBoundingClientRect();
    }};
    const start = box(seen.indexOf(from));
    const end = box(seen.indexOf(to) + to.length - 1);
    return {{ x: start.left + 1, y: (start.top + start.bottom) / 2,
              endX: end.right - 1, endY: (end.top + end.bottom) / 2 }};
}}"""
SELECT = f"""(root, [from, to]) => {{
    {TEXT}
    const start = point(seen.indexOf(from));
    const end = point(seen.indexOf(to) + to.length);
    getSelection().setBaseAndExtent(...start, ...end);
}}"""
GEOMETRY = """() => {
    const bar = document.querySelector('.chat-selection').getBoundingClientRect();
    const chat = document.querySelector('#chat .chat-view').getBoundingClientRect();
    const range = getSelection().getRangeAt(0);
    const lines = [...range.getClientRects()].filter((r) => r.width > 0);
    const meets = (r) => r.left < bar.right && r.right > bar.left
        && r.top < bar.bottom && r.bottom > bar.top;
    return {
        inside: bar.left >= chat.left && bar.right <= chat.right
            && bar.top >= chat.top && bar.bottom <= chat.bottom,
        covers: lines.some(meets),
        top: bar.top,
        line: lines[0].top,
        bar: [bar.left, bar.top, bar.right, bar.bottom].map(Math.round),
        chat: [chat.left, chat.top, chat.right, chat.bottom].map(Math.round),
    };
}"""
SELECTED = "getSelection().toString()"
ACTIONS = ["Comment", "Talk about it", "Read aloud", "Copy"]
"""The bar's actions, in the Ona cockpit's order, for a harness that cannot copy its
conversation and so offers no Side chat."""


@pytest.fixture
def kernel() -> Iterator[Served]:
    harness = FakeHarness(capabilities=replace(CAPABILITIES, terminal=True))
    with served(None, free_port(), harness, place=FakePlace()) as serving:
        yield serving


def create(kernel: Served, name: str, *steps: Any) -> str:
    id: str = kernel.call("kernel.sessions.create", {**NEW, "name": name})["id"]

    async def work() -> None:
        kernel.harness.session(id).play(*steps)

    kernel.run(work)
    return id


SPACES = "Keep the spaces:\n\n```\nfirst line   \n\n  second line  \n```\n"
SPACED = "first line   \n\n  second line  \n"
"""The code of SPACES: spaces at its lines' ends, a blank line and a last newline."""


LONG_TURNS = 8
"""The later turns of `conversation`, which make the chat scroll."""


def conversation(kernel: Served) -> str:
    """A session with an earlier turn, prose, code, tool calls and later turns that make it
    scroll."""
    changes = "\n\n".join(f"Change {n} of yesterday is in the notes." for n in range(8))
    earlier = [Takes("What changed yesterday?"), Says(changes, chat_script.usage("e1")), Finishes()]
    spaces = [Takes("Show the spaces"), Says(SPACES, chat_script.usage("s1")), Finishes()]
    steps = [*earlier, *chat_script.steps(), *spaces, *chat_script.long_steps(LONG_TURNS)]
    return create(kernel, "Fix the login flow", *steps)


LAST = f"Answer {LONG_TURNS - 1}: the part is"
"""Words of the last answer of `conversation`."""


def arrived(page: Page, last: str = LAST) -> None:
    """Wait for the whole conversation, whose last answer has the words `last`: until its last
    turn is drawn and done, a later turn takes the chat back to its end, which carries a
    selection out of sight with its bar and moves the words under the mouse. The selection
    itself stays (test_chat_selection_turn.py)."""
    expect(page.locator("#chat .msg.agent .msg-body", has_text=last)).to_be_visible()
    expect(page.locator("#chat .chat-state")).to_contain_text("Idle")


def spaced(page: Page) -> Locator:
    return page.locator("#chat .msg.agent .msg-body", has_text="Keep the spaces")


def page_for(
    browser: Browser, kernel: Served, scheme: Scheme = "light", size: ViewportSize = WIDE
) -> Opened:
    context = browser.new_context(viewport=size, color_scheme=scheme)
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=kernel.address)
    # The same actions on every computer: speech with a voice, so Read aloud is offered.
    context.add_init_script(SPEECH.read_text())
    opened = Opened(context, kernel.address)
    choose(opened.page, "Fix the login flow")
    expect(answer(opened.page)).to_contain_text("def login(form):")
    arrived(opened.page)
    return opened


def choose(page: Page, name: str) -> None:
    # In a narrow window the sidebar starts collapsed and opens over the chat.
    if page.locator(".sidebar").is_hidden():
        page.get_by_role("button", name="Show the sidebar").click()
    page.locator(".row", has_text=name).locator(".row-main").click()


def answer(page: Page) -> Locator:
    return page.locator("#chat .msg.agent .msg-body", has_text="sends the password")


def centre(root: Locator) -> None:
    root.evaluate("(node) => node.scrollIntoView({ block: 'center' })")


def drag(page: Page, root: Locator, start: str, end: str) -> None:
    centre(root)
    where: dict[str, float] = root.evaluate(POINTS, [start, end])
    page.mouse.move(where["x"], where["y"])
    page.mouse.down()
    page.mouse.move(where["endX"], where["endY"], steps=8)
    page.mouse.up()


def select(root: Locator, start: str, end: str) -> None:
    centre(root)
    root.evaluate(SELECT, [start, end])


def bar(page: Page) -> Locator:
    return page.get_by_role("toolbar", name="Selected text")


def copied(page: Page) -> str:
    bar(page).get_by_role("button", name="Copy").click()
    expect(bar(page).get_by_role("status")).to_have_text("Copied")
    text: str = page.evaluate("navigator.clipboard.readText()")
    return text


def beside(page: Page) -> dict[str, Any]:
    """Where the bar is, checked to lie inside the chat and off the selection."""
    found: dict[str, Any] = page.evaluate(GEOMETRY)
    assert found["inside"], found
    assert not found["covers"], found
    return found


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_mouse_selection_shows_the_bar_beside_it_inside_the_chat_and_it_follows_a_scroll(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    conversation(kernel)
    opened = page_for(browser, kernel, scheme)
    page = opened.page
    expect(bar(page)).to_be_hidden()

    drag(page, answer(page), "login form sends", "password")
    expect(bar(page)).to_be_visible()
    copy = bar(page).get_by_role("button", name="Copy")
    expect(copy).to_have_attribute("title", "Copy the selected text")
    expect(bar(page).get_by_role("button")).to_have_text(ACTIONS)
    shown = beside(page)
    assert shown["top"] < shown["line"]

    page.locator("#chat .chat-list").evaluate("(list) => { list.scrollTop -= 60; }")
    page.wait_for_function(
        """(top) => Math.abs(
            document.querySelector('.chat-selection').getBoundingClientRect().top - top) > 30""",
        arg=shown["top"],
    )
    moved = beside(page)
    assert abs((moved["top"] - shown["top"]) - (moved["line"] - shown["line"])) <= 1
    page.locator("#chat .chat-list").evaluate("(list) => { list.scrollTop = list.scrollHeight; }")
    expect(bar(page)).to_be_hidden()
    centre(answer(page))
    expect(bar(page)).to_be_visible()
    assert copied(page) == "login form sends the password"
    expect(bar(page)).to_be_hidden()
    assert page.evaluate(SELECTED) == "login form sends the password"
    assert opened.console == []
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_at_a_narrow_width_the_bar_stays_inside_the_chat(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    conversation(kernel)
    opened = page_for(browser, kernel, scheme, NARROW)
    page = opened.page
    drag(page, answer(page), "Here is the fix", "fix")
    expect(bar(page)).to_be_visible()
    beside(page)
    opened.close()


def test_the_bar_goes_when_the_selection_clears_on_esc_on_a_click_elsewhere_and_with_the_session(
    browser: Browser, kernel: Served
) -> None:
    conversation(kernel)
    create(kernel, "Other", Takes("Hello"), Says("Hi there.", chat_script.usage("o1")), Finishes())
    opened = page_for(browser, kernel)
    page = opened.page

    select(answer(page), "sends", "twice")
    expect(bar(page)).to_be_visible()
    page.evaluate("getSelection().removeAllRanges()")
    expect(bar(page)).to_be_hidden()

    select(answer(page), "sends", "twice")
    expect(bar(page)).to_be_visible()
    page.keyboard.press("Escape")
    expect(bar(page)).to_be_hidden()
    assert page.evaluate(SELECTED) == "sends the password twice"
    page.wait_for_timeout(400)
    expect(bar(page)).to_be_hidden()

    drag(page, answer(page), "check runs", "once")
    expect(bar(page)).to_be_visible()
    page.get_by_role("heading", name="Sessions").click()
    expect(bar(page)).to_be_hidden()

    drag(page, answer(page), "check runs", "once")
    expect(bar(page)).to_be_visible()
    choose(page, "Other")
    expect(page.locator("#chat .msg.agent .msg-body")).to_have_text(["Hi there."])
    expect(bar(page)).to_be_hidden()
    opened.close()


def test_no_bar_for_the_message_field_the_terminal_or_a_selection_across_controls(
    browser: Browser, kernel: Served
) -> None:
    conversation(kernel)
    opened = page_for(browser, kernel)
    page = opened.page
    items = page.locator("#chat .chat-items")

    def hidden_after() -> None:
        page.wait_for_timeout(400)
        expect(bar(page)).to_be_hidden()

    select(items, "Why does the login", "sends the password")
    hidden_after()
    select(items, "sends the password", "markup shown")
    hidden_after()
    box = page.locator("#chat .chat-text")
    box.fill("A draft to select")
    box.select_text()
    hidden_after()

    view_button(page, "Chat and terminal").click()
    screen = page.locator("#terminal .xterm-screen")
    expect(screen).to_be_visible()
    box_of = screen.bounding_box()
    assert box_of is not None
    page.mouse.move(box_of["x"] + 5, box_of["y"] + 5)
    page.mouse.down()
    page.mouse.move(box_of["x"] + 200, box_of["y"] + 40, steps=6)
    page.mouse.up()
    hidden_after()

    drag(page, answer(page), "login form", "password")
    expect(bar(page)).to_be_visible()
    view_button(page, "Terminal").click()
    expect(bar(page)).to_be_hidden()
    opened.close()


def test_the_keyboard_reaches_the_bar_while_the_selection_stays_and_esc_goes_back(
    browser: Browser, kernel: Served
) -> None:
    conversation(kernel)
    opened = page_for(browser, kernel)
    page = opened.page
    select(answer(page), "sends", "password")
    page.locator("#chat .chat-list").focus()
    for _ in range(6):
        page.keyboard.press("Shift+ArrowRight")
    expect(bar(page)).to_be_visible()
    assert page.evaluate(SELECTED) == "sends the password twice"

    page.keyboard.press("Tab")
    comment = bar(page).get_by_role("button", name="Comment")
    talk = bar(page).get_by_role("button", name="Talk about it")
    copy = bar(page).get_by_role("button", name="Copy")
    expect(comment).to_be_focused()
    page.keyboard.press("ArrowRight")
    expect(talk).to_be_focused()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    expect(copy).to_be_focused()
    page.keyboard.press("ArrowRight")
    expect(comment).to_be_focused()
    assert page.evaluate(SELECTED) == "sends the password twice"
    page.keyboard.press("Escape")
    expect(bar(page)).to_be_hidden()
    expect(page.locator("#chat .chat-list")).to_be_focused()
    assert page.evaluate(SELECTED) == "sends the password twice"

    select(answer(page), "check runs", "once")
    page.locator("#chat .chat-list").focus()
    expect(bar(page)).to_be_visible()
    page.keyboard.press("Tab")
    page.keyboard.press("End")
    expect(copy).to_be_focused()
    page.keyboard.press("Enter")
    expect(bar(page).get_by_role("status")).to_have_text("Copied")
    assert page.evaluate("navigator.clipboard.readText()") == "check runs once"
    expect(bar(page)).to_be_hidden()
    expect(page.locator("#chat .chat-list")).to_be_focused()
    opened.close()


def test_copy_hands_on_the_text_as_seen_with_code_exact_and_without_times(
    browser: Browser, kernel: Served
) -> None:
    conversation(kernel)
    opened = page_for(browser, kernel)
    page = opened.page

    select(answer(page), "sends the password", 'form["password"])')
    expect(bar(page)).to_be_visible()
    assert copied(page) == (
        "sends the password twice. Here is the fix:\n\n"
        'def login(form):\n    return check(form["user"], form["password"])'
    )
    select(answer(page), "    return", 'form["password"])')
    assert copied(page) == '    return check(form["user"], form["password"])'
    select(spaced(page), "first line", "second line  \n")
    assert copied(page) == SPACED
    select(spaced(page), "\n  second line", "second line  ")
    assert copied(page) == "\n  second line  "

    question = page.locator("#chat .msg.person", has_text="Why does the login fail?")
    question.locator(".msg-body").scroll_into_view_if_needed()
    select(question, "Why", question.locator(".msg-time").inner_text())
    expect(bar(page)).to_be_visible()
    assert copied(page) == "Why does the login fail?"
    question.locator(".msg-body").click(click_count=3)
    expect(bar(page)).to_be_visible()
    assert copied(page) == "Why does the login fail?"
    opened.close()


def test_a_refused_clipboard_is_said_in_the_bar_and_the_selection_stays(
    browser: Browser, kernel: Served
) -> None:
    conversation(kernel)
    context = browser.new_context(viewport=WIDE)
    context.add_init_script(REFUSING)
    opened = Opened(context, kernel.address)
    page = opened.page
    choose(page, "Fix the login flow")
    expect(answer(page)).to_contain_text("def login(form):")

    drag(page, answer(page), "login form", "password")
    bar(page).get_by_role("button", name="Copy").click()
    refusal = bar(page).get_by_role("status")
    expect(refusal).to_have_text(
        "The browser did not let the page copy. The text stays selected: copy it with Ctrl+C."
    )
    expect(refusal).to_have_class("chat-selection-status refused")
    assert page.evaluate(SELECTED) == "login form sends the password"
    beside(page)
    opened.close()

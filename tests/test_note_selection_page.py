"""The actions for text selected in a note, in a browser against a kernel with the fake
harness: the chat's own bar over a selection in a note beside the chat, in both themes,
inside the note's frame and off the selection, in its headings, tables, lists, code and a
figure's text, without the change marks; Comment quoting the passage in the message field of
the session the note is shown with, from the note named by its title, a table cell after
its row's first cell, and on a telephone back in the chat; one bar at a time; Read aloud
highlighting the passage in the note until a key pressed there; no bar while the note is
edited; and on the note's own page, the bar without Comment."""

from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, ViewportSize, expect

from qoqpit.testing.places import FakePlace
from tests.messages import key
from tests.page import Opened, Served, show_sidebar, regular_answers
from tests.test_chat_selection_page import ACTIONS, SPEECH, Scheme, bar
from tests.test_page_notes import choose, kernel, local, session, view

__all__ = ["kernel", "local"]

WIDE: ViewportSize = {"width": 1280, "height": 760}
PHONE: ViewportSize = {"width": 390, "height": 844}
CODE = "npm run e2e -- --browsers chromium,webkit\n  --retries   2"
REPORT = (
    "<h1>Build report</h1><p>The checks of the last four builds.</p><h2>Results</h2>"
    "<table><tr><th>Build</th><th>Checks passed</th><th>Time</th></tr>"
    "<tr><td>184</td><td>3 of 4</td><td>5 min 08 s</td></tr>"
    "<tr><td>185</td><td>4 of 4</td><td>5 min 31 s</td></tr></table>"
    "<ul><li>Chromium runs first.</li><li>WebKit runs second.</li></ul>"
    f"<pre><code>{CODE}</code></pre>"
    "<figure><svg viewBox='0 0 40 20' width='120'><rect x='1' y='1' width='18' height='18'/>"
    "</svg><figcaption>Build times by browser</figcaption></figure>"
)
FIRST = "<h1>Steps</h1><p>Fix the redirect.</p><p>Old step.</p><p>Read the login code.</p>"
SECOND = "<h1>Steps</h1><p>Fix the redirect after sign-in.</p><p>Read the login code.</p>"
FRAME = "#note iframe"
OWN = ".note-page iframe"
# The text of the first element `tag` of the note in `frame` that holds `from`, as its text
# nodes hold it, and the node and offset of a place in it.
TEXT = """
    const doc = document.querySelector(frame).contentDocument;
    const root = [...doc.querySelectorAll(tag)].find((node) => node.textContent.includes(from));
    root.scrollIntoView({ block: 'center' });
    const nodes = [];
    let seen = '';
    const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        nodes.push([walker.currentNode, seen.length]);
        seen += walker.currentNode.data;
    }
    const point = (offset) => {
        const [node, start] = nodes.findLast(([, start]) => start <= offset);
        return [node, offset - start];
    };
"""
SELECT = f"""([frame, tag, from, to]) => {{
    {TEXT}
    const start = point(seen.indexOf(from));
    const end = point(seen.indexOf(to) + to.length);
    doc.getSelection().setBaseAndExtent(...start, ...end);
}}"""
GEOMETRY = """(frame) => {
    const box = document.querySelector(frame);
    const shift = box.getBoundingClientRect();
    const bar = [...document.querySelectorAll('.chat-selection')]
        .find((node) => !node.hidden).getBoundingClientRect();
    const range = box.contentDocument.getSelection().getRangeAt(0);
    const lines = [...range.getClientRects()].filter((r) => r.width > 0)
        .map((r) => new DOMRect(r.x + shift.left, r.y + shift.top, r.width, r.height));
    const meets = (r) => r.left < bar.right && r.right > bar.left
        && r.top < bar.bottom && r.bottom > bar.top;
    return {
        inside: bar.left >= shift.left && bar.right <= shift.right
            && bar.top >= shift.top && bar.bottom <= shift.bottom,
        covers: lines.some(meets),
    };
}"""
FIELD = "#chat .chat-compose"


@pytest.fixture
def report(kernel: Served) -> str:
    created = kernel.call(
        "kernel.notes.create",
        {"title": "Build report", "content": REPORT, "session": session(kernel, "Planner")},
    )
    return str(created["id"])


def opened(
    browser: Browser, kernel: Served, scheme: Scheme = "light", size: ViewportSize = WIDE
) -> Opened:
    context = browser.new_context(viewport=size, color_scheme=scheme)
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=kernel.address)
    # Speech with a voice, so that Read aloud is offered.
    context.add_init_script(SPEECH.read_text())
    return Opened(context, kernel.address)


def beside(page: Page, title: str = "Build report", *, phone: bool = False) -> None:
    """Open the note `title` of the Planner beside its chat; on a telephone, from the head's
    menu, in the chat's place."""
    if phone:
        show_sidebar(page)
    choose(page, "Planner")
    expect(page.locator("#chat .chat-state")).to_contain_text("Idle")
    if phone:
        page.locator("#session-menu").click()
        page.get_by_role("menuitem", name=title).click()
    else:
        page.locator("#notes").get_by_role("button", name=title).click()
    expect(page.frame_locator(FRAME).locator("h1")).to_be_visible()


def select(page: Page, tag: str, start: str, end: str, frame: str = FRAME) -> None:
    page.evaluate(SELECT, [frame, tag, start, end])
    expect(bar(page)).to_be_visible()


def pick(page: Page, tag: str, text: str) -> None:
    """Select the words of the element `tag` with `text` in the note by a triple click, as a
    person does with the mouse. Why not a drag: Chromium does not finish a pointer's move
    pressed in the note's frame, which runs no script."""
    page.frame_locator(FRAME).locator(tag, has_text=text).click(click_count=3)


def copied(page: Page) -> str:
    bar(page).get_by_role("button", name="Copy").click()
    expect(bar(page).get_by_role("status")).to_have_text("Copied")
    text: str = page.evaluate("navigator.clipboard.readText()")
    expect(bar(page)).to_be_hidden()
    return text


def quotes(page: Page) -> Locator:
    return page.locator(f"{FIELD} .compose-quote")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.usefixtures("report")
def test_a_selection_in_a_note_beside_the_chat_has_the_chats_bar_in_every_part_of_it(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    shown = opened(browser, kernel, scheme)
    page = shown.page
    beside(page)
    expect(page.locator("#chat")).to_be_visible()

    pick(page, "td", "3 of 4")
    expect(bar(page)).to_be_visible()
    expect(page.locator("#note .chat-selection")).to_be_visible()
    expect(page.locator("#chat .chat-selection")).to_be_hidden()
    expect(bar(page).get_by_role("button")).to_have_text(ACTIONS)
    geometry: dict[str, Any] = page.evaluate(GEOMETRY, FRAME)
    assert geometry["inside"], geometry
    assert not geometry["covers"], geometry
    # Esc in the note, where the focus is after a click, closes the bar.
    page.keyboard.press("Escape")
    expect(bar(page)).to_be_hidden()

    pick(page, "td", "3 of 4")
    expect(bar(page)).to_be_visible()
    page.keyboard.press("Tab")
    expect(bar(page).get_by_role("button", name="Comment")).to_be_focused()
    page.keyboard.press("End")
    expect(bar(page).get_by_role("button", name="Copy")).to_be_focused()
    page.keyboard.press("Enter")
    expect(bar(page).get_by_role("status")).to_have_text("Copied")
    assert page.evaluate("navigator.clipboard.readText()") == "3 of 4"

    for tag, start, end, text in (
        ("h2", "Results", "Results", "Results"),
        ("li", "WebKit", "second.", "WebKit runs second."),
        ("pre", "npm", "retries   2", CODE),
        ("pre", "  --retries", "retries   2", "  --retries   2"),
        ("figcaption", "Build times", "browser", "Build times by browser"),
    ):
        select(page, tag, start, end)
        assert copied(page) == text, tag
    select(page, "table", "185", "5 min 31 s")
    assert copied(page) == "185\t4 of 4\t5 min 31 s"
    shown.close()


@pytest.mark.usefixtures("report")
def test_comment_quotes_the_passage_from_the_note_in_the_message_field_of_its_session(
    browser: Browser, kernel: Served
) -> None:
    regular_answers(kernel)
    shown = opened(browser, kernel)
    page = shown.page
    beside(page)

    select(page, "td", "3 of 4", "3 of 4")
    bar(page).get_by_role("button", name="Comment").click()
    expect(bar(page)).to_be_hidden()
    expect(quotes(page)).to_have_count(1)
    expect(page.locator(f"{FIELD} .compose-quote-from")).to_have_text("From the note Build report")
    expect(page.locator(f"{FIELD} .compose-quote-text")).to_have_text("184 · 3 of 4")
    expect(page.locator(f"{FIELD} .compose-quote-comment")).to_be_focused()
    page.keyboard.type("Which check failed?")

    select(page, "h2", "Results", "Results")
    bar(page).get_by_role("button", name="Comment").click()
    expect(page.locator(f"{FIELD} .compose-quote-text")).to_have_text(["184 · 3 of 4", "Results"])
    expect(page.locator(f"{FIELD} .compose-quote-comment").nth(1)).to_be_focused()
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    expect(quotes(page)).to_have_count(0)
    sent = (
        "From the note Build report:\n> 184 · 3 of 4\n\nWhich check failed?\n\n"
        "From the note Build report:\n> Results"
    )
    planner = kernel.harness.session(session(kernel, "Planner"))
    for _ in range(50):
        if sent in planner.received:
            break
        page.wait_for_timeout(100)
    # Why: before it, the session's agent may be told that the note it holds was started.
    assert planner.received[-1] == sent
    assert all(text.startswith("[") for text in planner.received[:-1]), planner.received
    message = page.locator("#chat .msg.person", has_text="Which check failed?")
    expect(message.locator(".msg-quote-from")).to_have_text(
        ["From the note Build report", "From the note Build report"]
    )
    # One bar at a time: a press in the note closes the chat's.
    expect(page.locator("#chat .chat-state")).to_contain_text("Idle")
    # Why: the chat draws the message again as the turn ends, which would drop a selection.
    page.wait_for_timeout(500)
    message.locator(".msg-said").evaluate("(node) => getSelection().selectAllChildren(node)")
    expect(page.locator("#chat .chat-selection")).to_be_visible()
    page.frame_locator(FRAME).locator("h1").click()
    expect(page.locator("#chat .chat-selection")).to_be_hidden()
    shown.close()


@pytest.mark.usefixtures("report")
def test_read_aloud_reads_a_passage_of_the_note_highlighted_there_until_a_key_in_it(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    page.evaluate("window.__voice.speakFor = 60000")
    beside(page)

    pick(page, "li", "Chromium runs first.")
    selected = page.evaluate(
        f"document.querySelector('{FRAME}').contentDocument.getSelection().getRangeAt(0).toString()"
    )
    bar(page).get_by_role("button", name="Read aloud").click()
    reading = page.locator("#chat .selection-reading")
    expect(reading).to_contain_text("Reading the selection aloud")
    assert page.evaluate("window.__voice.spoken.at(-1).text") == "Chromium runs first."
    lit = f"""() => {{
        const found = document.querySelector('{FRAME}').contentWindow.CSS.highlights
            .get('qoqpit-reading');
        return found ? [...found].map((range) => range.toString()) : [];
    }}"""
    assert page.evaluate(lit) == [selected]
    page.frame_locator(FRAME).locator("h1").click()
    page.keyboard.press("KeyX")
    expect(reading).to_be_hidden()
    assert page.evaluate(lit) == []
    shown.close()


def test_the_change_marks_of_a_note_stay_out_of_the_selected_text(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    planner = session(kernel, "Planner")
    created = kernel.call(
        "kernel.notes.create", {"title": "Login steps", "content": FIRST, "session": planner}
    )
    shown = opened(browser, kernel)
    page = shown.page
    beside(page, "Login steps")
    view(page, "Chat")
    kernel.call(
        "kernel.notes.write",
        {"id": created["id"], "content": SECOND, "base": 1, "key": key(local, planner)},
    )
    page.locator("#notes").get_by_role("button", name="Login steps").click()
    frame = page.frame_locator(FRAME)
    expect(frame.locator("del.q-del")).to_have_text(["redirect. "])
    expect(frame.locator("p.q-removed")).to_have_text("Old step.")

    select(page, "p", "Fix the", "sign-in.")
    assert copied(page) == "Fix the redirect after sign-in."
    select(page, "body", "after sign-in.", "Read the")
    assert copied(page) == "after sign-in.\n\nRead the"
    shown.close()


@pytest.mark.usefixtures("report")
def test_no_bar_is_shown_while_the_note_is_edited(browser: Browser, kernel: Served) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    beside(page)
    select(page, "td", "3 of 4", "3 of 4")

    page.locator("#note").get_by_role("button", name="Edit", exact=True).click()
    edited = page.frame_locator("#note .note-edit-frame").locator("body[contenteditable=true]")
    expect(edited).to_be_visible()
    expect(bar(page)).to_be_hidden()
    page.evaluate(SELECT, ["#note .note-edit-frame", "td", "3 of 4", "3 of 4"])
    # Why: a bar would come once the selection settles (150 ms).
    page.wait_for_timeout(400)
    expect(bar(page)).to_be_hidden()

    page.get_by_role("toolbar", name="Edit Build report").get_by_role(
        "button", name="Cancel"
    ).click()
    expect(page.locator(".note-editor")).to_have_count(0)
    select(page, "td", "5 min 31 s", "5 min 31 s")
    expect(bar(page).get_by_role("button")).to_have_text(ACTIONS)
    shown.close()


@pytest.mark.usefixtures("report")
def test_on_the_notes_own_page_the_bar_has_no_comment(browser: Browser, kernel: Served) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    page.locator("#open-notes").click()
    page.locator(".note-row", has_text="Build report").locator(".note-row-main").click()
    expect(page.frame_locator(OWN).locator("h1")).to_have_text("Build report")

    select(page, "td", "3 of 4", "3 of 4", frame=OWN)
    expect(page.locator(".note-page .chat-selection")).to_be_visible()
    # Why: Talk about it talks with a session, and none is shown with the note here.
    expect(bar(page).get_by_role("button")).to_have_text(["Copy"])
    geometry: dict[str, Any] = page.evaluate(GEOMETRY, OWN)
    assert geometry["inside"], geometry
    assert copied(page) == "3 of 4"
    shown.close()


@pytest.mark.usefixtures("report")
def test_on_a_telephone_comment_goes_back_to_the_chat_with_the_quote(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel, size=PHONE)
    page = shown.page
    beside(page, phone=True)
    expect(page.locator("#chat")).to_be_hidden()

    select(page, "td", "3 of 4", "3 of 4")
    geometry: dict[str, Any] = page.evaluate(GEOMETRY, FRAME)
    assert geometry["inside"], geometry
    assert not geometry["covers"], geometry
    # Read aloud says it is reading in a line of the chat, which the note covers here, and
    # Talk about it talks in that chat, so neither is offered.
    expect(bar(page).get_by_role("button")).to_have_text(["Comment", "Copy"])
    bar(page).get_by_role("button", name="Comment").click()
    expect(page.locator("#chat")).to_be_visible()
    expect(page.locator(f"{FIELD} .compose-quote-text")).to_have_text("184 · 3 of 4")
    expect(page.locator(f"{FIELD} .compose-quote-comment")).to_be_focused()
    shown.close()

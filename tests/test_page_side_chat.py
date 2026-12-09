"""The side chat in the page, in a browser against a kernel with a fake harness that copies
conversations: opened from the head's menu, or from the bar over a selection with the
passage quoted, floating and moved by its head, docked, kept across a reload and shown only
with its session, its summary sent back into the session's chat under its label, closed
and read later, the whole room at the narrow width; and its logic without a kernel. Its
screenshots go to the folder `QOQPIT_SHOTS` names."""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.side_chats import SENT_BACK, SUMMARY
from qoqpit.testing.fake_copying import CopyingFakeHarness
from qoqpit.testing.fake_harness import Finishes, Says, Step
from tests.chats import usage
from tests.head import head_menu
from tests.kernel import free_port
from tests.messages import place
from tests.page import Opened, Served, regular_answers, served
from tests.page_modules import modules, run
from tests.test_chat_selection_page import SELECT, bar, centre
from tests.test_page_session_changes import Scheme

ASKED = "Prepare the release notes for the sidebar update."
QUESTION = "Which change should come first?"
AGREED = "We agreed to lead with the narrower sidebar and put keyboard shortcuts second."
SETTLED = "Lead with the narrower sidebar; put keyboard shortcuts in the second paragraph."
TAKEN = "Reordered: the narrower sidebar now opens the notes, and the shortcuts follow."
NARROW = 600
"""The page's narrow width, below which the sidebar is folded away (sidebar-frame.js)."""


def answer(text: str) -> list[Step]:
    if text.startswith(SUMMARY):
        return [Says(SETTLED, usage("summary")), Finishes()]
    if SENT_BACK in text:
        return [Says(TAKEN, usage("taken")), Finishes()]
    if text == QUESTION:
        return [Says(AGREED, usage("agreed")), Finishes()]
    return [Says("The sidebar can be resized; drag its edge.", usage(f"r-{text}")), Finishes()]


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    harness = CopyingFakeHarness(answer=answer)
    with served(tmp_path / "data", free_port(), harness, place=place()) as serving:
        regular_answers(serving)
        yield serving


def start(kernel: Served, name: str, text: str | None = ASKED) -> str:
    params = {"harness": "fake", "place": "local", "folder": "/src/acme-shop", "name": name}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    if text is not None:
        kernel.call("kernel.sessions.send", {"id": id, "text": text})
    return id


def opened(
    browser: Browser, kernel: Served, name: str, width: int = 1360, scheme: Scheme = "light"
) -> Opened:
    context = browser.new_context(
        viewport={"width": width, "height": 820}, color_scheme=scheme, locale="en-US"
    )
    shown = Opened(context, kernel.address)
    if width <= NARROW:
        shown.page.get_by_role("button", name="Show the sidebar").click()
    shown.row(name).locator(".row-main").click()
    expect(shown.page.locator("#title")).to_have_text(name)
    expect(shown.page.locator("#chat .msg.agent")).to_have_count(1)
    return shown


def open_side_chat(page: Page) -> Any:
    head_menu(page).get_by_role("menuitem", name="Side chat", exact=True).click()
    side = page.locator("#side-chat")
    expect(side).to_be_visible()
    return side


def ask(side: Any) -> None:
    box = side.locator(".chat-text")
    expect(box).to_have_attribute("placeholder", "Ask in the side chat")
    box.fill(QUESTION)
    box.press("Enter")
    expect(side.locator(".msg.agent")).to_contain_text(AGREED)


def test_it_opens_from_the_menu_floats_moves_docks_and_stays_across_a_reload(
    browser: Browser, kernel: Served
) -> None:
    id = start(kernel, "Release notes")
    start(kernel, "Build checks", None)
    shown = opened(browser, kernel, "Release notes")
    page = shown.page

    side = open_side_chat(page)
    expect(side.locator(".side-chat-name")).to_have_text("Side chat")
    expect(side.locator(".side-chat-from")).to_have_text("from Release notes")
    expect(side).to_have_attribute("data-docked", "false")
    ask(side)
    expect(side.locator(".msg")).to_have_count(2)
    expect(page.locator(".row")).to_have_count(2)
    [listed] = kernel.call("kernel.sideChats.list")["sideChats"]
    assert listed["session"] == id

    box = side.bounding_box()
    head = side.locator(".side-chat-head").bounding_box()
    assert box is not None
    assert head is not None
    page.mouse.move(head["x"] + 60, head["y"] + 20)
    page.mouse.down()
    page.mouse.move(head["x"] - 140, head["y"] + 80, steps=4)
    page.mouse.up()
    moved = side.bounding_box()
    assert moved is not None
    assert (round(moved["x"] - box["x"]), round(moved["y"] - box["y"])) == (-200, 60)

    page.reload()
    expect(side).to_be_visible()
    again = side.bounding_box()
    assert again is not None
    assert (round(again["x"]), round(again["y"])) == (round(moved["x"]), round(moved["y"]))
    expect(side.locator(".msg.agent")).to_contain_text(AGREED)

    side.get_by_role("button", name="Dock beside the chat").click()
    expect(side).to_have_attribute("data-docked", "true")
    chat, docked = page.locator("#chat").bounding_box(), side.bounding_box()
    assert chat is not None
    assert docked is not None
    assert docked["x"] >= chat["x"] + chat["width"] - 1
    page.reload()
    expect(side).to_have_attribute("data-docked", "true")

    shown.row("Build checks").locator(".row-main").click()
    expect(side).to_be_hidden()
    shown.row("Release notes").locator(".row-main").click()
    expect(side).to_be_visible()
    side.get_by_role("button", name="Undock into a floating window").click()
    expect(side).to_have_attribute("data-docked", "false")
    shown.close()


def test_side_chat_in_the_bar_over_a_selection_opens_it_with_the_passage_quoted(
    browser: Browser, kernel: Served
) -> None:
    start(kernel, "Release notes")
    shown = opened(browser, kernel, "Release notes")
    page = shown.page
    answer = page.locator("#chat .msg.agent .msg-body")
    centre(answer)
    answer.evaluate(SELECT, ["sidebar", "resized"])
    side_chat = bar(page).get_by_role("button", name="Side chat")
    expect(side_chat).to_have_attribute("title", "Open a side chat with this passage quoted")
    expect(side_chat).not_to_have_attribute("aria-disabled", "true")
    side_chat.click()

    side = page.locator("#side-chat")
    expect(side).to_be_visible()
    expect(side.locator(".side-chat-from")).to_have_text("from Release notes")
    box = side.locator(".chat-text")
    expect(box).to_have_value("> sidebar can be resized\n\n")
    expect(box).to_be_focused()
    expect(bar(page)).to_be_hidden()
    shown.close()


def test_send_back_puts_one_summary_into_the_session_under_its_label(
    browser: Browser, kernel: Served
) -> None:
    start(kernel, "Release notes")
    shown = opened(browser, kernel, "Release notes")
    page = shown.page
    side = open_side_chat(page)
    ask(side)

    side.get_by_role("button", name="Send back").click()
    expect(side.locator(".side-chat-back-text")).to_contain_text("Sent to Release notes at")
    summary = page.locator("#chat .msg.from-side-chat")
    expect(summary).to_have_count(1)
    expect(summary.locator(".msg-from")).to_have_text("From the side chat")
    expect(summary.locator(".msg-body")).to_have_text(SETTLED)
    expect(page.locator("#chat .msg.agent").last).to_contain_text(TAKEN)
    expect(side.locator(".msg-body", has_text=SETTLED)).to_have_count(1)
    assert shown.errors == []
    shown.close()


def test_closing_stops_it_and_leaves_it_to_read_from_the_menu(
    browser: Browser, kernel: Served
) -> None:
    start(kernel, "Release notes")
    shown = opened(browser, kernel, "Release notes")
    page = shown.page
    side = open_side_chat(page)
    ask(side)

    side.get_by_role("button", name="Close the side chat; its agent stops").click()
    expect(side).to_have_attribute("data-closed", "")
    expect(side.locator(".side-chat-from")).to_have_text("from Release notes · closed")
    expect(side.locator(".side-chat-closed")).to_contain_text(
        "Its agent stopped; the conversation stays readable."
    )
    expect(side.locator(".chat-compose")).to_be_hidden()
    expect(side.locator(".side-chat-back")).to_be_hidden()
    expect(side.locator(".msg.agent")).to_contain_text(AGREED)
    [closed] = kernel.call("kernel.sideChats.list")["sideChats"]
    assert closed["chat"]["state"] == "ended"

    side.get_by_role("button", name="Put the side chat away").click()
    expect(side).to_be_hidden()
    head_menu(page).get_by_role("menuitem", name="Read the closed side chat").click()
    expect(side).to_be_visible()
    expect(side.locator(".msg.agent")).to_contain_text(AGREED)
    shown.close()


def test_at_the_narrow_width_it_takes_the_whole_room(browser: Browser, kernel: Served) -> None:
    start(kernel, "Release notes")
    shown = opened(browser, kernel, "Release notes", width=560)
    page = shown.page
    side = open_side_chat(page)
    expect(side.get_by_role("button", name="Dock beside the chat")).to_be_hidden()

    room, box = page.locator("#workspace").bounding_box(), side.bounding_box()
    assert room is not None
    assert box is not None
    assert (box["x"], box["y"], box["width"], box["height"]) == (
        room["x"],
        room["y"],
        room["width"],
        room["height"],
    )
    shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1360, 560])
def test_it_looks_right_in_both_themes_at_a_wide_and_a_narrow_width(
    browser: Browser, kernel: Served, scheme: Scheme, width: int, tmp_path: Path
) -> None:
    """Floating, docked, the summary in the session's chat, and closed."""
    start(kernel, "Release notes")
    shown = opened(browser, kernel, "Release notes", width=width, scheme=scheme)
    page = shown.page
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    size = "wide" if width > 900 else "narrow"

    def shot(state: str) -> None:
        page.screenshot(path=shots / f"{state}-{scheme}-{size}.png")

    side = open_side_chat(page)
    ask(side)
    page.mouse.move(0, 0)
    shot("floating")
    if size == "wide":
        side.get_by_role("button", name="Dock beside the chat").click()
        expect(side).to_have_attribute("data-docked", "true")
    shot("docked")
    side.get_by_role("button", name="Send back").click()
    expect(side.locator(".side-chat-back-text")).to_contain_text("Sent to")
    side.get_by_role("button", name="Close the side chat; its agent stops").click()
    expect(side).to_have_attribute("data-closed", "")
    expect(page.locator("#chat .msg.agent").last).to_contain_text(TAKEN)
    shot("closed")
    side.get_by_role("button", name="Put the side chat away").click()
    expect(side).to_be_hidden()
    shot("summary")
    shown.close()


LOGIC = """
const side = await import('/side-chat.js');
const offer = await import('/side-chat-selection.js');
const model = await import('/chat-model.js');
const kept = new Map();
const store = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v) };
side.keepPlace(store, 's1', { shown: true });
side.keepPlace(store, 's1', { x: 40 });
const open = { session: 's1', chat: { id: 'c2', state: 'idle' } };
const closed = { session: 's1', chat: { id: 'c1', state: 'ended' } };
const registered = [];
const registry = {
  register: (id, action) => { registered.push([id, action.label]); return () => {}; },
};
const panel = {
  harnesses: ['fake'],
  session: { id: 's1' },
  quote: async (_, text) => registered.push(text),
};
const action = offer.sideChatAction(panel);
const session = { id: 's1', harness: 'fake', state: 'idle' };
await action.run({ text: 'One\\n\\nTwo', session: 's1', source: 'message' });
const room = { width: 1000, height: 700 };
const line = (back) => side.sendBackLine({ sendBack: back }, 'Plan');
return {
  places: side.readPlaces(store),
  sideChat: [
    side.sideChatOf([closed, open], 's1').chat.id,
    side.sideChatOf([closed], 's1').chat.id,
    side.sideChatOf([], 's1'),
  ],
  lines: [
    side.sendBackLine({}, 'Plan').text,
    line({ state: 'writing' }),
    line({ state: 'failed', reason: 'it ended' }).text,
  ],
  inside: [
    side.keptInside({ width: 400, height: 500, room }),
    side.keptInside({ x: -50, y: 900, width: 400, height: 500, room }),
  ],
  quoted: [offer.quoted('One\\n\\nTwo\\n'), offer.quoted('Line', 'the note')],
  offered: [offer.offerSideChat(null, panel), typeof offer.offerSideChat(registry, panel)],
  available: [
    action.available({ session: 's1' }, session),
    action.available({ session: 's1' }, { ...session, harness: 'other' }),
    action.available({ session: 's1' }, null),
  ],
  registered,
  label: model.senderLabel({ kind: 'session', session: 'c2', sideChat: true }, () => 'Plan'),
};
"""


def test_its_logic_keeps_places_lines_and_the_quote(browser: Browser) -> None:
    with modules(browser) as page:
        found = run(page, LOGIC)

    assert found["places"] == {"s1": {"shown": True, "x": 40}}
    assert found["sideChat"] == ["c2", "c1", None]
    assert found["lines"] == [
        "Send what you agreed to Plan as one message.",
        {"text": "The side chat is writing its summary…", "busy": True},
        "Nothing was sent: it ended",
    ]
    assert found["inside"] == [{"x": 584, "y": 16}, {"x": 8, "y": 192}]
    assert found["quoted"] == ["> One\n>\n> Two", "From the note:\n> Line"]
    assert found["offered"] == [None, "function"]
    assert found["available"] == [True, False, False]
    assert found["registered"] == ["> One\n>\n> Two", ["side-chat", "Side chat"]]
    assert found["label"] == "From the side chat"

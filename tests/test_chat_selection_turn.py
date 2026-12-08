"""A passage selected in an older answer while the agent sends its next turn, in a browser
against a kernel with the fake harness: the whole conversation drawn first, then a passage
selected and the answer's node, the selected text, the chat's scroll and the bar noted, and
only then the next turn played step by step. The answer keeps its node and the selection
its text; a person at the chat's end is taken to the new turn, which may carry the passage
out of sight and the bar with it until it is seen again, and a person who scrolled up stays
where they were with the bar shown. Copy from the bar copies the passage exactly after the
turn, in both cases."""

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_harness import CAPABILITIES, FakeHarness, Finishes, Returns, Says, Takes
from qoqpit.testing.places import FakePlace
from tests import chat_script
from tests.kernel import free_port
from tests.page import Served, served
from tests.test_chat_selection_page import (
    LAST,
    LONG_TURNS,
    SELECT,
    answer,
    bar,
    centre,
    conversation,
    copied,
    drag,
    page_for,
)

NEXT = f"Answer {LONG_TURNS}: the part is"
"""Words of the answer of the turn played after the passage is selected."""

# The answer's node is kept by reference, so that the same node can be told from a new one
# drawn for its event.
KEEP = "(node) => { window.kept = node; window.keptBody = node.querySelector('.msg-body'); }"
MEASURE = """(id) => {
    const list = document.querySelector('#chat .chat-list');
    const node = document.querySelector(`#chat .msg[data-id="${id}"]`);
    const selection = getSelection();
    const range = selection.rangeCount > 0 ? selection.getRangeAt(0) : null;
    const area = list.getBoundingClientRect();
    const lines = range === null ? [] : [...range.getClientRects()].filter((r) => r.width > 0);
    return {
        same: window.kept === node,
        connected: window.kept.isConnected,
        body: window.keptBody === node.querySelector('.msg-body'),
        inside: range !== null && node.contains(range.commonAncestorContainer),
        text: selection.toString(),
        top: Math.round(list.scrollTop),
        end: list.scrollHeight - list.scrollTop - list.clientHeight <= 24,
        seen: lines.some((r) => r.bottom > area.top && r.top < area.bottom),
        bar: !document.querySelector('.chat-selection').hidden,
    };
}"""


@pytest.fixture
def kernel() -> Iterator[Served]:
    harness = FakeHarness(capabilities=replace(CAPABILITIES, terminal=True))
    with served(None, free_port(), harness, place=FakePlace()) as serving:
        yield serving


SHORT = f"{NEXT} **fine**."
LONG = "\n\n".join([SHORT, *(f"Line {line} of a long answer." for line in range(30))])
"""An answer long enough to carry an older passage out of sight at the chat's end."""


def next_turn(kernel: Served, id: str, said: str) -> None:
    """The agent's next turn, played a step at a time, so that each step changes the chat."""
    turn = LONG_TURNS
    reply = f"long-{turn}"
    steps = [
        Takes(f"Question {turn}"),
        chat_script.call("Read", {"file_path": f"src/part_{turn}.py"}, f"call-{turn}", reply),
        Returns(f"call-{turn}", "content"),
        Says(said, chat_script.usage(reply)),
        Finishes(),
    ]
    for step in steps:

        async def work(step: Any = step) -> None:
            kernel.harness.session(id).play(step)

        kernel.run(work)


def measure(page: Page, event: str) -> dict[str, Any]:
    found: dict[str, Any] = page.evaluate(MEASURE, event)
    return found


def through_turn(
    page: Page, kernel: Served, id: str, node: Locator, said: str = SHORT
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The selection noted before and after the next turn, once the turn is drawn."""
    event = node.get_attribute("data-id")
    assert event is not None
    node.evaluate(KEEP)
    before = measure(page, event)
    next_turn(kernel, id, said)
    expect(page.locator("#chat .msg.agent .msg-body", has_text=NEXT)).to_be_visible()
    expect(page.locator("#chat .chat-state")).to_contain_text("Idle")
    # The bar's own check of a changed selection, if any, has run.
    page.wait_for_timeout(400)
    after = measure(page, event)
    return before, after


KEPT = {"same": True, "connected": True, "body": True, "inside": True}
"""The answer's node and its body the same objects after the turn, the selection still in it."""


def state(found: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: found[key] for key in keys}


@pytest.mark.parametrize("said", [SHORT, LONG], ids=["short", "long"])
def test_at_the_chat_end_the_turn_moves_the_chat_and_the_selection_stays(
    browser: Browser, kernel: Served, said: str
) -> None:
    id = conversation(kernel)
    page = page_for(browser, kernel).page
    last = page.locator("#chat .msg.agent", has_text=LAST)
    # Selected where it is, at the chat's end, without scrolling to it.
    last.locator(".msg-body").evaluate(SELECT, ["the part is", "the part is"])
    expect(bar(page)).to_be_visible()

    before, after = through_turn(page, kernel, id, last, said)

    assert state(before, "end", "seen", "bar", "text") == {
        "end": True,
        "seen": True,
        "bar": True,
        "text": "the part is",
    }
    assert state(after, *KEPT, "text") == {**KEPT, "text": "the part is"}
    # The chat follows its new turn; a passage carried out of sight takes the bar with it.
    assert after["end"], after
    assert after["top"] > before["top"], after
    shown = said == SHORT
    assert state(after, "seen", "bar") == {"seen": shown, "bar": shown}
    if not shown:
        centre(last)
    expect(bar(page)).to_be_visible()
    assert copied(page) == "the part is"


def test_scrolled_up_the_turn_leaves_the_chat_and_the_bar_where_they_are(
    browser: Browser, kernel: Served
) -> None:
    id = conversation(kernel)
    page = page_for(browser, kernel).page
    older = page.locator("#chat .msg.agent", has_text="sends the password")
    drag(page, answer(page), "sends", "twice")
    expect(bar(page)).to_be_visible()

    before, after = through_turn(page, kernel, id, older)

    passage = {"seen": True, "bar": True, "text": "sends the password twice"}
    assert state(before, "end", *passage) == {"end": False, **passage}
    assert state(after, *KEPT, "end", *passage) == {**KEPT, "end": False, **passage}
    assert after["top"] == before["top"], (before, after)
    expect(page.get_by_role("button", name="Jump to the newest")).to_be_visible()
    assert copied(page) == "sends the password twice"

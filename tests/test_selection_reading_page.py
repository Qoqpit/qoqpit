"""Read aloud for text selected in the chat, in a browser against a kernel with the fake
harness and stand-ins for the browser's speech: the passage alone is read with the voice
and speed of the settings, its code named and skipped and a bare address said as "a link";
it stays highlighted with Stop above the message field while it is read; Stop, Esc, its
end, another passage, a whole answer and the voice conversation end it; and the action is
offered only where the browser can speak, in the light and the dark theme and narrow."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, ViewportSize, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import create, play
from tests.test_chat_selection_page import SELECT, Scheme, bar, centre
from tests.test_voice_page import STAND_INS

ANSWER = """The **report** is ready at https://example.com/report today.

```
rm -rf build
```

Then run it again, and see [the guide](https://example.com/guide)."""
OTHER = "A second answer that is short."
NO_SPEECH = "delete window.speechSynthesis; delete window.SpeechSynthesisUtterance;"
# Speech whose voices come after the page started, when the test calls `__voicesCome()`,
# as Chromium gives them on `voiceschanged`.
VOICES_LATER = """(() => {
    const all = speechSynthesis.getVoices().slice();
    let given = [];
    speechSynthesis.getVoices = () => given;
    window.__voicesCome = () => {
        given = all;
        speechSynthesis.dispatchEvent(new Event('voiceschanged'));
    };
})();"""
# Speech that fails on the next utterance, as Chromium without a speech engine does.
FAILING = """window.__failNext = () => {
    const speak = speechSynthesis.speak;
    speechSynthesis.speak = (utterance) => {
        speechSynthesis.speak = speak;
        setTimeout(() => utterance.onerror?.({ error: 'synthesis-failed' }), 10);
    };
};"""
WIDE: ViewportSize = {"width": 1100, "height": 640}
BEFORE_READ = ["Comment", "Talk about it"]
"""The bar's actions before Read aloud, in the Ona cockpit's order; the fake harness cannot
copy its conversation, so there is no Side chat."""
HIGHLIGHTED = """() => {
    const found = CSS.highlights.get('qoqpit-reading');
    return found ? [...found].map((range) => range.toString()) : [];
}"""


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        id = create(serving, "Reading")
        play(serving, id, Takes("Status?"), Says(ANSWER, usage("r1")), Finishes())
        play(serving, id, Takes("More?"), Says(OTHER, usage("r2")), Finishes())
        yield serving


def opened(
    browser: Browser,
    kernel: Served,
    *scripts: str,
    scheme: Scheme = "light",
    size: ViewportSize = WIDE,
) -> Opened:
    context = browser.new_context(locale="en-US", color_scheme=scheme, viewport=size)
    context.add_init_script("\n".join((STAND_INS.read_text(), *scripts)))
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=kernel.address)
    shown = Opened(context, kernel.address)
    page = shown.page
    if page.locator(".sidebar").is_hidden():
        page.get_by_role("button", name="Show the sidebar").click()
    shown.row("Reading").locator(".row-main").click()
    expect(answer(page)).to_contain_text("Then run it again")
    page.evaluate("window.__voice.speakFor = 60000")
    return shown


def answer(page: Page) -> Locator:
    return page.locator("#chat .msg.agent .msg-body", has_text="report is ready")


def other(page: Page) -> Locator:
    return page.locator("#chat .msg.agent .msg-body", has_text="second answer")


def select(root: Locator, start: str, end: str) -> None:
    centre(root)
    root.evaluate(SELECT, [start, end])


def read(page: Page, root: Locator, start: str, end: str) -> None:
    select(root, start, end)
    # Why: the bar follows a new selection once it settles (150 ms), and until then may
    # still show for the one before.
    page.wait_for_timeout(300)
    bar(page).get_by_role("button", name="Read aloud").click()


def spoken(page: Page) -> Any:
    return page.evaluate("window.__voice.spoken.at(-1)")


def line(page: Page) -> Locator:
    return page.locator(".selection-reading")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_passage_alone_is_read_with_the_settings_skipping_code_and_highlighted(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    kernel.call("kernel.settings.set", {"key": "kernel.voiceRate", "value": 1.5})
    shown = opened(browser, kernel, scheme=scheme)
    page = shown.page

    read(page, answer(page), "report", "again")
    expect(line(page)).to_be_visible()
    expect(line(page)).to_contain_text("Reading the selection aloud")
    expect(bar(page)).to_be_hidden()
    assert spoken(page) == {
        "text": "report is ready at a link today. A code block. Then run it again.",
        "lang": "en-US",
        "voice": "Samantha",
        "rate": 1.5,
    }
    assert page.evaluate(HIGHLIGHTED) == [page.evaluate("getSelection().getRangeAt(0).toString()")]
    expect(answer(page).locator("..").locator(".voice-read")).to_have_attribute(
        "aria-label", "Read aloud"
    )

    line(page).get_by_role("button", name="Stop reading").click()
    expect(line(page)).to_be_hidden()
    assert page.evaluate(HIGHLIGHTED) == []
    assert page.evaluate("window.__voice.cancels") >= 1
    assert shown.console == []
    shown.close()


def test_esc_its_end_another_passage_an_answer_and_the_conversation_stop_it(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page

    read(page, answer(page), "report", "today")
    expect(line(page)).to_be_visible()
    page.keyboard.press("Escape")
    expect(line(page)).to_be_hidden()
    assert page.evaluate(HIGHLIGHTED) == []

    read(page, answer(page), "report", "ready")
    read(page, other(page), "second", "short")
    expect(line(page)).to_be_visible()
    assert spoken(page)["text"] == "second answer that is short."
    assert page.evaluate(HIGHLIGHTED) == ["second answer that is short"]

    other(page).locator("..").locator(".voice-read").click()
    expect(line(page)).to_be_hidden()
    assert page.evaluate(HIGHLIGHTED) == []
    assert spoken(page)["text"] == OTHER
    page.keyboard.press("Shift")

    read(page, answer(page), "Then", "again")
    expect(line(page)).to_be_visible()
    assert spoken(page)["text"] == "Then run it again."
    page.locator(".voice-talk-button").click()
    page.get_by_role("button", name="Start talking").click()
    expect(line(page)).to_be_hidden()
    page.locator(".voice-talk-button").click()

    page.evaluate("window.__voice.speakFor = 50")
    read(page, answer(page), "run", "again")
    expect(line(page)).to_be_hidden()
    assert spoken(page)["text"] == "run it again."
    assert page.evaluate(HIGHLIGHTED) == []
    shown.close()


def test_code_alone_is_named_and_the_action_is_offered_only_where_the_browser_speaks(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    read(page, answer(page).locator("pre"), "rm", "build")
    expect(line(page)).to_be_visible()
    assert spoken(page)["text"] == "A code block."
    line(page).get_by_role("button", name="Stop reading").click()

    kernel.call("kernel.settings.set", {"key": "kernel.voice", "value": False})
    select(answer(page), "report", "today")
    expect(bar(page)).to_be_visible()
    # Why: with the voice off, Talk about it cannot listen either.
    expect(bar(page).get_by_role("button")).to_have_text(["Comment", "Copy"])
    shown.close()

    silent = opened(browser, kernel, NO_SPEECH)
    page = silent.page
    kernel.call("kernel.settings.set", {"key": "kernel.voice", "value": True})
    select(answer(page), "report", "today")
    expect(bar(page)).to_be_visible()
    expect(bar(page).get_by_role("button")).to_have_text([*BEFORE_READ, "Copy"])
    silent.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_at_a_narrow_width_stop_stays_above_the_message_field(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    shown = opened(browser, kernel, scheme=scheme, size={"width": 420, "height": 640})
    page = shown.page
    read(page, answer(page), "report", "again")
    expect(line(page)).to_be_visible()
    box: dict[str, float] = line(page).evaluate(
        """(node) => {
            const own = node.getBoundingClientRect();
            const field = document.querySelector('#chat textarea').getBoundingClientRect();
            return { left: own.left, right: own.right, bottom: own.bottom, top: field.top };
        }"""
    )
    assert box["left"] >= 0
    assert box["right"] <= 420
    assert box["bottom"] <= box["top"]
    shown.close()


def test_without_a_voice_read_aloud_is_not_offered_until_one_comes_and_then_it_reads(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel, VOICES_LATER)
    page = shown.page
    select(answer(page), "report", "today")
    expect(bar(page)).to_be_visible()
    expect(bar(page).get_by_role("button")).to_have_text([*BEFORE_READ, "Copy"])
    assert page.evaluate("window.__voice.spoken") == []

    page.evaluate("window.__voicesCome()")
    expect(bar(page).get_by_role("button")).to_have_text([*BEFORE_READ, "Read aloud", "Copy"])
    assert page.evaluate("window.__voice.spoken") == []
    bar(page).get_by_role("button", name="Read aloud").click()
    expect(line(page)).to_be_visible()
    assert spoken(page)["text"] == "report is ready at a link today."
    assert spoken(page)["voice"] == "Samantha"
    shown.close()


def test_a_failure_while_reading_is_said_and_copy_stays(browser: Browser, kernel: Served) -> None:
    shown = opened(browser, kernel, FAILING)
    page = shown.page
    page.evaluate("window.__failNext()")
    read(page, answer(page), "report", "today")
    expect(line(page)).to_contain_text("The browser could not read it aloud (synthesis-failed)")
    expect(line(page).get_by_role("button", name="Stop reading")).to_be_hidden()
    assert page.evaluate(HIGHLIGHTED) == []

    select(answer(page), "Then", "again")
    expect(bar(page).get_by_role("button")).to_have_text([*BEFORE_READ, "Read aloud", "Copy"])
    bar(page).get_by_role("button", name="Copy").click()
    expect(bar(page).get_by_role("status")).to_have_text("Copied")
    read(page, answer(page), "run", "again")
    expect(line(page)).to_contain_text("Reading the selection aloud")
    expect(line(page).get_by_role("button", name="Stop reading")).to_be_visible()
    shown.close()

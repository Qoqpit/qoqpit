"""Talk about a selected passage by voice, in a browser against a kernel with the fake
harness and stand-ins for the browser's listening, speaking and tones: Talk about it starts
the session's conversation and listens at once, with the passage highlighted and standing
above the message field as the quote of the next utterance, which goes with what is said as
one message in the quotation form, once, and the answer is read aloud, the conversation's
figure saying each step; the quote removed before speaking, an empty Manual turn, silence and Esc
send nothing; a refused microphone is said in the bar and in the figure with Try again, which
Esc or its end button puts away; the
action is shown only where the browser can listen; and each state in the light and the dark
theme, wide and narrow."""

import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, ViewportSize, expect

from qoqpit.kernel.voice import BRIEF
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import create, play
from tests.test_chat_selection_page import Scheme, bar
from tests.test_page_sleep import until
from tests.test_selection_reading_page import select
from tests.test_voice_page import NO_LISTENING, STAND_INS, hear

QUESTION = "What is ready for the release? Check that the export fits on one page."
ANSWER = (
    "The export is ready. The table now fits on one page: I narrowed its columns and moved "
    "the notes under it."
)
PASSAGE = "The table now fits on one page"
SAID = "Does that include the footer?"
FOOTER = "Yes. The footer is on the same page, under the table."
REFUSED = (
    "The browser refused the microphone. Allow it for this site in the browser, then try "
    "again. Nothing was sent."
)
WIDE: ViewportSize = {"width": 1100, "height": 700}
NARROW: ViewportSize = {"width": 420, "height": 760}
REFUSAL = re.compile(r"\brefused\b")
MARKED = """() => {
    const found = CSS.highlights.get('qoqpit-talk-about');
    return found ? [...found].map((range) => range.toString()) : [];
}"""


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    harness = FakeHarness(answer=lambda _: [Says(FOOTER, usage("f")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as serving:
        id = create(serving, "Release notes")
        play(serving, id, Takes(QUESTION), Says(ANSWER, usage("r1")), Finishes())
        yield serving


def opened(
    browser: Browser,
    kernel: Served,
    *scripts: str,
    scheme: Scheme = "light",
    size: ViewportSize = WIDE,
) -> Opened:
    # Why: the orb pulses; Playwright clicks only an element that holds still.
    context = browser.new_context(
        locale="en-US", color_scheme=scheme, viewport=size, reduced_motion="reduce"
    )
    context.add_init_script("\n".join((STAND_INS.read_text(), *scripts)))
    shown = Opened(context, kernel.address)
    page = shown.page
    if page.locator(".sidebar").is_hidden():
        page.get_by_role("button", name="Show the sidebar").click()
    shown.row("Release notes").locator(".row-main").click()
    expect(answer(page)).to_contain_text("moved the notes")
    return shown


def answer(page: Page) -> Locator:
    return page.locator("#chat .msg.agent .msg-body", has_text="export is ready")


def talk_about(page: Page) -> None:
    # Why: the bar follows a selection once it settles (150 ms); cleared first, the same
    # words selected again show it again.
    page.evaluate("getSelection().removeAllRanges()")
    page.wait_for_timeout(300)
    select(answer(page), "The table", "one page")
    page.wait_for_timeout(300)
    bar(page).get_by_role("button", name="Talk about it").click()


def quote(page: Page) -> Locator:
    return page.locator("#chat .talk-quote")


def orb(page: Page) -> Locator:
    return page.locator("#chat .voice")


def sent(page: Page) -> Locator:
    return page.locator("#chat .msg.person .msg-body")


def received(kernel: Served) -> list[str]:
    [session] = kernel.harness.sessions.values()
    return list(session.received)


def test_talk_about_it_listens_and_the_next_utterance_carries_the_quote_once(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page

    talk_about(page)
    expect(orb(page).locator(".voice-step")).to_have_text("Listening… speak about the quote")
    expect(quote(page)).to_be_visible()
    expect(quote(page).locator(".talk-quote-label")).to_have_text("Quote for your next utterance")
    expect(quote(page).locator(".talk-quote-text")).to_have_text(PASSAGE)
    expect(bar(page)).to_be_hidden()
    assert page.evaluate(MARKED) == [PASSAGE]
    assert page.evaluate("window.__voice.listening().length") == 1
    expect(page.locator("#chat .chat-text")).to_have_value("")

    hear(page, SAID, final=True)
    expect(sent(page)).to_have_count(2)
    expect(sent(page).last.locator(".msg-quote-text")).to_have_text(PASSAGE)
    expect(sent(page).last.locator(".msg-said")).to_have_text(SAID)
    expect(quote(page)).to_be_hidden()
    until(lambda: page.evaluate("window.__voice.spoken.map((s) => s.text)"), [FOOTER])
    assert page.evaluate(MARKED) == []

    hear(page, "Thanks.", final=True)
    expect(sent(page)).to_have_count(3)
    expect(sent(page).last).to_have_text("Thanks.")
    until(
        lambda: received(kernel),
        [f"> {PASSAGE}\n\n{SAID}\n\n{BRIEF}", f"Thanks.\n\n{BRIEF}"],
    )
    assert shown.console == []
    shown.close()


def test_a_removed_quote_an_empty_manual_turn_silence_and_esc_send_nothing(
    browser: Browser, kernel: Served
) -> None:
    kernel.call("kernel.settings.set", {"key": "kernel.voiceMode", "value": "manual"})
    shown = opened(browser, kernel)
    page = shown.page

    talk_about(page)
    expect(orb(page).locator(".voice-keys")).to_have_text("Tap or Space sends · Esc ends")
    expect(quote(page)).to_be_visible()
    quote(page).get_by_role("button", name="Remove the quote").click()
    expect(quote(page)).to_be_hidden()
    assert page.evaluate(MARKED) == []
    hear(page, "Is the footer there?", final=True)
    orb(page).get_by_role("button", name="Send your turn").click()
    expect(sent(page).last).to_have_text("Is the footer there?")

    talk_about(page)
    expect(quote(page)).to_be_visible()
    orb(page).get_by_role("button", name="Send your turn").click()
    expect(quote(page)).to_be_hidden()
    expect(orb(page).locator(".voice-step")).not_to_have_text("Listening… speak about the quote")

    talk_about(page)
    expect(quote(page)).to_be_visible()
    # Why: in a turn open with nothing said, the pause of Auto must not send anything either.
    time.sleep(2.5)
    page.keyboard.press("Escape")
    expect(orb(page)).to_be_hidden()
    expect(quote(page)).to_be_hidden()
    expect(sent(page)).to_have_count(2)
    until(lambda: received(kernel), [f"Is the footer there?\n\n{BRIEF}"])
    shown.close()


def test_in_auto_silence_sends_nothing_and_the_quote_waits(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    talk_about(page)
    expect(quote(page)).to_be_visible()
    time.sleep(2.5)
    expect(sent(page)).to_have_count(1)
    expect(quote(page)).to_be_visible()
    # Why: the session's row keeps the focus, and a control keeps its own Esc.
    page.locator("#chat .chat-list").focus()
    page.keyboard.press("Escape")
    expect(quote(page)).to_be_hidden()
    assert received(kernel) == []
    shown.close()


def test_a_refused_microphone_is_said_in_the_bar_and_at_the_conversation_with_try_again(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    page.evaluate("window.__voice.refuse = 'not-allowed'")

    talk_about(page)
    expect(bar(page).get_by_role("status")).to_have_text("The browser refused the microphone")
    expect(orb(page)).to_have_class(REFUSAL)
    expect(orb(page).locator(".voice-step")).to_have_text(REFUSED)
    expect(orb(page).locator(".voice-orb")).to_have_attribute("data-phase", "ready")
    expect(page.locator("#chat .voice-note")).to_be_hidden()
    expect(quote(page)).to_be_hidden()
    expect(page.locator("#chat .chat-text")).to_have_value("")
    assert page.evaluate(MARKED) == []

    assert page.evaluate("window.__voice.listening().length") == 0

    page.evaluate("window.__voice.refuse = null")
    orb(page).locator(".voice-retry").click()
    expect(orb(page)).not_to_have_class(REFUSAL)
    expect(quote(page).locator(".talk-quote-text")).to_have_text(PASSAGE)
    expect(orb(page).locator(".voice-step")).to_have_text("Listening… speak about the quote")
    hear(page, SAID, final=True)
    expect(sent(page).last.locator(".msg-quote-text")).to_have_text(PASSAGE)
    until(lambda: received(kernel), [f"> {PASSAGE}\n\n{SAID}\n\n{BRIEF}"])
    shown.close()


def test_the_action_is_shown_only_where_the_browser_can_listen(
    browser: Browser, kernel: Served
) -> None:
    deaf = opened(browser, kernel, NO_LISTENING)
    page = deaf.page
    select(answer(page), "The table", "one page")
    expect(bar(page)).to_be_visible()
    expect(bar(page).get_by_role("button")).to_have_text(["Comment", "Read aloud", "Copy"])
    deaf.close()

    shown = opened(browser, kernel)
    page = shown.page
    select(answer(page), "The table", "one page")
    talk = bar(page).get_by_role("button", name="Talk about it")
    expect(talk).not_to_have_attribute("aria-disabled", "true")
    expect(talk).to_have_attribute(
        "title", "Talk about it: what you say next goes with it as a quote"
    )
    kernel.call("kernel.settings.set", {"key": "kernel.voice", "value": False})
    page.keyboard.press("Escape")
    select(answer(page), "The export", "is ready")
    expect(bar(page).get_by_role("button")).to_have_text(["Comment", "Copy"])
    shown.close()


def test_a_refusal_in_the_figure_goes_with_its_end_button_or_esc(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    page.evaluate("window.__voice.refuse = 'not-allowed'")
    talk_about(page)
    expect(orb(page).locator(".voice-step")).to_have_text(REFUSED)
    orb(page).get_by_role("button", name="End the conversation").click()
    expect(orb(page)).to_be_hidden()

    talk_about(page)
    expect(orb(page).locator(".voice-step")).to_have_text(REFUSED)
    page.locator("#chat .chat-list").focus()
    page.keyboard.press("Escape")
    expect(orb(page)).to_be_hidden()
    assert received(kernel) == []
    shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("size", [WIDE, NARROW], ids=["wide", "narrow"])
def test_it_looks_right_in_both_themes_wide_and_narrow(
    browser: Browser, kernel: Served, scheme: Scheme, size: ViewportSize, tmp_path: Path
) -> None:
    """Its screenshots go to the folder `QOQPIT_SHOTS` names, for a person to look at."""
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    width = "wide" if size == WIDE else "narrow"
    shown = opened(browser, kernel, scheme=scheme, size=size)
    page = shown.page
    page.evaluate("window.__voice.speakFor = 60000")

    select(answer(page), "The table", "one page")
    expect(bar(page)).to_be_visible()
    page.screenshot(path=shots / f"bubble-{scheme}-{width}.png")

    page.evaluate("window.__voice.refuse = 'not-allowed'")
    bar(page).get_by_role("button", name="Talk about it").click()
    expect(orb(page).locator(".voice-retry")).to_be_visible()
    page.screenshot(path=shots / f"refused-{scheme}-{width}.png")
    page.evaluate("window.__voice.refuse = null")

    orb(page).locator(".voice-retry").click()
    expect(quote(page)).to_be_visible()
    fits: bool = quote(page).evaluate(
        "(node) => node.getBoundingClientRect().right <= innerWidth"
        " && node.scrollWidth <= node.clientWidth"
    )
    # Why: the pointer left over the quote's remove button would draw it hovered.
    page.mouse.move(size["width"] / 2, 300)
    page.screenshot(path=shots / f"listening-{scheme}-{width}.png")

    hear(page, SAID, final=True)
    expect(orb(page).locator(".voice-orb")).to_have_attribute("data-phase", "speaking")
    page.screenshot(path=shots / f"sent-{scheme}-{width}.png")

    assert fits
    assert shown.console == []
    shown.close()

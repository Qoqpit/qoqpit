"""Comment on a selected passage, in a browser against a kernel with the fake harness: the
passage quoted above the message field with the cursor in its comment line, several
quotes each with its comment and remove button, sent as one message in the quotation form
and drawn as quotes with comments, also when it is queued, sent from elsewhere or read
again after a reload; the quotes kept with the draft through a change of session and a
reload; a long quote one shortened line sent whole, code exact; the chat kept at its
newest message; and Talk about it shown off until its part registers, and Side chat only
for a harness that copies its conversation."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests import chat_script
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, regular_answers, served
from tests.test_chat_page import at_end, create, play
from tests.test_chat_selection_page import SELECT, Scheme, bar, centre

CODE = "npm run e2e --  --browsers chromium,webkit\n    retries   2"
ANSWER = (
    "All four builds since Monday passed their checks. Build 187 took 6 min 10 s, a minute "
    "longer than 184, because the end-to-end tests now run in two browsers, Chromium and "
    "WebKit, on every pull request to main and on every branch that asks for a release.\n\n"
    f"```\n{CODE}\n```\n"
)
SHORT = "Build 187 took 6 min 10 s"
LONG = "because the end-to-end tests now run in two browsers, Chromium and WebKit, on every pull"
FIELD = "#chat .chat-compose"


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        regular_answers(serving)
        yield serving


def release(kernel: Served, name: str = "Release notes") -> str:
    id = create(kernel, name)
    play(kernel, id, Takes("Summarize the build checks."), Says(ANSWER, usage("q1")), Finishes())
    return id


def opened(browser: Browser, kernel: Served, scheme: Scheme = "light") -> Opened:
    context = browser.new_context(color_scheme=scheme, viewport={"width": 1100, "height": 700})
    shown = Opened(context, kernel.address)
    choose(shown.page, "Release notes")
    return shown


def choose(page: Page, name: str) -> None:
    page.locator(".row", has_text=name).locator(".row-main").click()
    expect(page.locator("#chat .chat-state")).to_contain_text("Idle")


def answer(page: Page) -> Locator:
    return page.locator("#chat .msg.agent .msg-body", has_text="passed their checks")


def comment(page: Page, start: str, end: str) -> None:
    """Select the answer's words from `start` to `end` and choose Comment."""
    centre(answer(page))
    answer(page).evaluate(SELECT, [start, end])
    # Why: the bar follows a new selection once it settles (150 ms).
    page.wait_for_timeout(300)
    bar(page).get_by_role("button", name="Comment").click()


def quotes(page: Page) -> Locator:
    return page.locator(f"{FIELD} .compose-quote")


def comments(page: Page) -> Locator:
    return page.locator(f"{FIELD} .compose-quote-comment")


def received(page: Page, kernel: Served, id: str) -> list[str]:
    """What the session's agent was given, once it was given something: the chat may draw a
    message before the harness has it."""
    for _ in range(50):
        if kernel.harness.session(id).received:
            break
        page.wait_for_timeout(100)
    return kernel.harness.session(id).received


def commented(page: Page, *values: str) -> None:
    """Check that the quotes above the field have the comments `values`, in their order."""
    expect(comments(page)).to_have_count(len(values))
    for at, value in enumerate(values):
        expect(comments(page).nth(at)).to_have_value(value)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_comment_quotes_passages_above_the_field_each_with_its_comment_and_sends_them(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    id = release(kernel)
    shown = opened(browser, kernel, scheme=scheme)
    page = shown.page

    comment(page, "Build 187", "10 s")
    expect(bar(page)).to_be_hidden()
    expect(quotes(page)).to_have_count(1)
    expect(page.locator(f"{FIELD} .compose-quote-text")).to_have_text(SHORT)
    expect(comments(page).first).to_be_focused()
    expect(page.locator("#chat .chat-text")).to_have_attribute(
        "placeholder", "Add a message, or send the comments"
    )
    page.keyboard.type("Say which step got slower.")
    comment(page, "a minute", "longer")
    comment(page, "Build 187", "10 s")
    expect(quotes(page)).to_have_count(2)
    expect(comments(page).first).to_be_focused()
    comments(page).last.fill("Not this one.")
    comment(page, "on every pull", "to main")
    expect(comments(page).last).to_be_focused()
    page.keyboard.type("Only on pull requests to main.")
    page.keyboard.press("Enter")
    expect(page.locator("#chat .chat-text")).to_be_focused()

    quotes(page).nth(1).get_by_role("button", name="Remove the quote").click()
    expect(quotes(page)).to_have_count(2)
    commented(page, "Say which step got slower.", "Only on pull requests to main.")
    page.locator("#chat .chat-text").fill("Thanks.")
    page.keyboard.press("Enter")

    expect(quotes(page)).to_have_count(0)
    expect(page.locator(f"{FIELD} .compose-quotes")).to_be_hidden()
    sent = (
        f"> {SHORT}\n\nSay which step got slower.\n\n"
        "> on every pull request to main\n\nOnly on pull requests to main.\n\nThanks."
    )
    message = page.locator("#chat .msg.person", has=page.locator(".msg-quote"))
    expect(message.locator(".msg-quote-text")).to_have_text(
        [SHORT, "on every pull request to main"]
    )
    expect(message.locator(".msg-said")).to_have_text(
        ["Say which step got slower.", "Only on pull requests to main.\n\nThanks."]
    )
    assert received(page, kernel, id) == [sent]
    assert page.evaluate("localStorage.getItem('qoqpit.quotes')") in (None, "{}")
    shown.close()


def test_quotes_stay_with_the_draft_through_a_change_of_session_a_reload_and_a_queue(
    browser: Browser, kernel: Served
) -> None:
    id = release(kernel)
    release(kernel, "Other")
    shown = opened(browser, kernel)
    page = shown.page
    comment(page, "Build 187", "10 s")
    page.keyboard.type("Which step?")

    choose(page, "Other")
    expect(quotes(page)).to_have_count(0)
    expect(page.locator("#chat .chat-text")).to_have_attribute("placeholder", "Message Other")
    choose(page, "Release notes")
    commented(page, "Which step?")
    page.reload()
    choose(page, "Release notes")
    expect(page.locator(f"{FIELD} .compose-quote-text")).to_have_text(SHORT)
    commented(page, "Which step?")

    play(kernel, id, Takes("Start"))
    expect(page.locator("#chat .chat-state")).to_contain_text("Working")
    comments(page).first.press("Enter")
    page.keyboard.press("Enter")
    waiting = page.locator("#chat .msg.person.waiting")
    expect(waiting.locator(".msg-quote-text")).to_have_text(SHORT)
    expect(waiting.locator(".msg-said")).to_have_text("Which step?")
    expect(quotes(page)).to_have_count(0)
    play(kernel, id, Takes(f"> {SHORT}\n\nWhich step?"))
    taken = page.locator("#chat .msg.person", has_text="Which step?")
    expect(taken).to_have_count(1)
    expect(taken.locator(".msg-quote-text")).to_have_text(SHORT)
    shown.close()


def test_a_message_with_quotes_from_elsewhere_is_drawn_as_quotes_with_code_exact(
    browser: Browser, kernel: Served
) -> None:
    id = release(kernel)
    quoted = "\n".join(f"> {line}" for line in CODE.split("\n"))
    kernel.call("kernel.sessions.send", {"id": id, "text": f"{quoted}\n\nWhy two retries?"})
    shown = opened(browser, kernel)
    page = shown.page
    message = page.locator("#chat .msg.person", has_text="Why two retries?")
    expect(message.locator(".msg-quote-text")).to_have_text(CODE)
    assert message.locator(".msg-quote-text").evaluate("(node) => node.textContent") == CODE
    expect(message.locator(".msg-said")).to_have_text("Why two retries?")
    page.reload()
    choose(page, "Release notes")
    expect(message.locator(".msg-quote-text")).to_have_text(CODE)
    shown.close()


def test_a_long_quote_is_one_shortened_line_and_code_goes_whole_and_exact(
    browser: Browser, kernel: Served
) -> None:
    id = release(kernel)
    shown = opened(browser, kernel)
    page = shown.page
    page.set_viewport_size({"width": 700, "height": 700})
    comment(page, "because the end-to-end", "every pull")
    line = page.locator(f"{FIELD} .compose-quote-text")
    expect(line).to_have_attribute("title", LONG)
    sizes = line.evaluate(
        """(node) => ({
            wide: node.scrollWidth > node.clientWidth,
            high: node.getBoundingClientRect().height,
        })"""
    )
    assert sizes["wide"]
    comment(page, "    retries", "retries   2")
    expect(quotes(page)).to_have_count(2)
    heights = page.locator(f"{FIELD} .compose-quote-text").evaluate_all(
        "(nodes) => nodes.map((node) => node.getBoundingClientRect().height)"
    )
    assert heights == [sizes["high"], sizes["high"]]
    page.keyboard.type("Why?")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    expect(quotes(page)).to_have_count(0)
    message = page.locator("#chat .msg.person", has_text="Why?")
    expect(message.locator(".msg-quote-text")).to_have_text([LONG, "    retries   2"])
    assert received(page, kernel, id) == [f"> {LONG}\n\n>     retries   2\n\nWhy?"]
    shown.close()


def test_a_quote_keeps_the_chat_at_its_newest_message(browser: Browser, kernel: Served) -> None:
    id = create(kernel, "Release notes")
    play(kernel, id, *chat_script.long_steps(20))
    play(kernel, id, Takes("Summarize the build checks."), Says(ANSWER, usage("q2")), Finishes())
    shown = opened(browser, kernel)
    page = shown.page
    expect(answer(page)).to_be_visible()
    page.wait_for_function(
        "() => { const l = document.querySelector('.chat-list');"
        " return l.scrollHeight - l.scrollTop - l.clientHeight <= 2; }"
    )
    answer(page).evaluate(SELECT, ["Build 187", "10 s"])
    page.wait_for_timeout(300)
    bar(page).get_by_role("button", name="Comment").click()
    expect(quotes(page)).to_have_count(1)
    assert at_end(page)
    page.reload()
    choose(page, "Release notes")
    expect(answer(page)).to_be_visible()
    expect(quotes(page)).to_have_count(1)
    page.wait_for_function(
        "() => { const l = document.querySelector('.chat-list');"
        " return l.scrollHeight - l.scrollTop - l.clientHeight <= 2; }"
    )
    quotes(page).get_by_role("button", name="Remove the quote").click()
    expect(quotes(page)).to_have_count(0)
    assert at_end(page)
    shown.close()


def test_talk_about_it_is_shown_off_until_it_registers_and_side_chat_needs_a_copying_harness(
    browser: Browser, kernel: Served
) -> None:
    id = release(kernel)
    shown = opened(browser, kernel)
    page = shown.page
    centre(answer(page))
    answer(page).evaluate(SELECT, ["Build 187", "10 s"])
    expect(bar(page)).to_be_visible()
    side = bar(page).get_by_role("button", name="Side chat")
    talk = bar(page).get_by_role("button", name="Talk about it")
    expect(bar(page).get_by_role("button").first).to_have_text("Comment")
    # The fake harness cannot copy its conversation, so its session offers no side chat.
    expect(side).to_have_count(0)
    expect(talk).to_have_attribute("aria-disabled", "true")
    expect(talk).to_have_attribute("title", "Talk about it is coming")
    # Why: the browser takes the click; Playwright waits for a button that is not off.
    talk.click(force=True)
    expect(bar(page)).to_be_visible()
    expect(quotes(page)).to_have_count(0)

    page.evaluate(
        """async () => {
            const { selectionActions } = await import('/selection-actions.js');
            selectionActions.register('side-chat', {
                label: 'Side chat', icon: 'side-chat', hint: 'Open a side chat about it',
                available: (selection, session) => selection.session === session.id,
                run: ({ text, session, source }) => { window.__asked = { text, session, source }; },
            });
        }"""
    )
    expect(side).to_have_attribute("title", "Open a side chat about it")
    side.click()
    expect(bar(page)).to_be_hidden()
    assert page.evaluate("window.__asked") == {"text": SHORT, "session": id, "source": "message"}
    shown.close()

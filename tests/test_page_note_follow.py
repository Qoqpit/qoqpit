"""Following a note read aloud, in a browser against a kernel with the fake harness and
stand-ins for the browser's speech: the strip under the note's bar with Stop while it is
read, the piece read highlighted in the note's frame and moving on with the reading, code
passed over; and a voice conversation that reads the note the person asks for as its own
speech, paused by their voice, going on and stopping as they say, with nothing sent to the
agent. The finding of a piece among the note's words, and its lighting that leaves out the
code between them, is tested as a module."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules
from tests.test_chat_page import create
from tests.test_page_sleep import until
from tests.test_voice_page import STAND_INS

TITLE = "Release checklist"
FIRST = (
    "What has to be true before acme-shop 4.2 goes out on Friday is written here, with every "
    "check below marked as done by the person who owns it and the release lead told about "
    "each one of them in time."
)
SECOND = (
    "The table fits on one page now, and the footer still names version 4.1, so the export "
    "waits for that fix before it goes to the release page."
)
THIRD = (
    "Docs refresh has two pages left, and the sharing settings of the release page are "
    "still to be reviewed."
)
CONTENT = (
    f"<h1>{TITLE}</h1><p>{FIRST}</p><h2>Export</h2><p>{SECOND}</p>"
    "<pre><code>npm run export:pdf</code></pre>"
    f"<p>{THIRD}</p>"
)
LIT = """(frame) => {
    const lit = frame.contentWindow.CSS.highlights.get('qoqpit-note-reading');
    return lit ? [...lit].map((range) => range.toString()).join('|') : null;
}"""
# The stand-in's utterance read to its end, as the browser says it.
READ_ON = """() => {
    const utterance = window.__voice.current;
    window.__voice.current = null;
    utterance.onend();
}"""


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        id = create(serving, "Release notes")
        serving.call("kernel.notes.create", {"title": TITLE, "content": CONTENT, "session": id})
        yield serving


def beside(browser: Browser, kernel: Served) -> tuple[Opened, Page]:
    context = browser.new_context(locale="en-US", viewport={"width": 1440, "height": 900})
    context.add_init_script(STAND_INS.read_text() + "\nwindow.__voice.speakFor = 60000;")
    shown = Opened(context, kernel.address)
    page = shown.page
    shown.row("Release notes").locator(".row-main").click()
    page.locator("#notes .note-tab", has_text=TITLE).click()
    expect(page.frame_locator("#note iframe").locator("h1")).to_have_text(TITLE)
    return shown, page


def said(page: Page) -> str:
    text: str = page.evaluate("window.__voice.spoken.at(-1)?.text ?? ''")
    return text


def lit(page: Page) -> str | None:
    found: str | None = page.locator("#note iframe").evaluate(LIT)
    return found


def strip(page: Page) -> Locator:
    return page.locator("#note .note-reading")


def test_the_part_read_is_highlighted_in_the_note_and_follows_the_reading(
    browser: Browser, kernel: Served
) -> None:
    shown, page = beside(browser, kernel)
    expect(strip(page)).to_be_hidden()
    page.locator("#note .note-toolbar .note-read").click()

    expect(strip(page)).to_have_text("Reading the note aloud · skips code and picturesStop")
    assert said(page) == f"{TITLE}."
    assert lit(page) == TITLE
    page.evaluate(READ_ON)
    until(lambda: lit(page), FIRST.removesuffix("."))
    assert said(page) == FIRST
    page.evaluate(READ_ON)
    # The heading and the paragraph under it are read as one piece, and lit together.
    until(lambda: lit(page), "Export|" + SECOND.removesuffix("."))
    assert said(page) == f"Export. {SECOND} A code block."

    strip(page).get_by_role("button", name="Stop reading the note").click()
    expect(strip(page)).to_be_hidden()
    assert lit(page) is None
    read = page.locator("#note .note-toolbar .note-read")
    expect(read).to_have_attribute("aria-pressed", "false")
    shown.close()


def test_a_voice_conversation_reads_the_note_asked_for_pausing_for_the_voice(
    browser: Browser, kernel: Served
) -> None:
    shown, page = beside(browser, kernel)
    id = kernel.call("kernel.sessions.list")["sessions"][0]["id"]
    page.get_by_role("button", name="Talk to this session").click()
    page.get_by_role("button", name="Start talking").click()
    group = page.get_by_role("group", name="Voice conversation with Release notes")
    hear = "([text, final]) => window.__voice.hear(text, final)"

    page.evaluate(hear, ["Read the Release checklist note.", True])
    expect(group.get_by_role("status")).to_have_text(f"Reading the note “{TITLE}”")
    assert said(page) == f"{TITLE}."
    expect(strip(page)).to_be_visible()
    until(lambda: lit(page), TITLE)
    page.evaluate(READ_ON)
    until(lambda: said(page), FIRST)
    count = page.evaluate("window.__voice.spoken.length")

    page.evaluate(hear, ["Wait a moment", False])
    expect(group.locator(".voice-orb")).to_have_attribute("data-phase", "hearing")
    expect(strip(page)).to_be_hidden()
    page.evaluate(hear, ["Go on", True])
    expect(group.locator(".voice-orb")).to_have_attribute("data-phase", "speaking")
    assert page.evaluate("window.__voice.spoken.length") == count + 1
    assert said(page) == FIRST
    until(lambda: lit(page), FIRST.removesuffix("."))

    page.evaluate(hear, ["Stop", False])
    page.evaluate(hear, ["Stop", True])
    expect(group.locator(".voice-orb")).to_have_attribute("data-phase", "listening")
    expect(strip(page)).to_be_hidden()
    assert lit(page) is None
    assert page.evaluate("window.__voice.spoken.length") == count + 1
    # Why: the session's agent is told that the note was started for it, and nothing else.
    received = kernel.harness.session(id).received
    started = f'[Another client started the note "{TITLE}"'
    assert all(text.startswith(started) for text in received), received
    shown.close()


def test_a_piece_is_found_among_the_notes_words_and_lit_without_the_code_between(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        found = page.evaluate(
            """async () => {
                const { wordsOf, locate, spans } = await import('/note-follow.js');
                const doc = new DOMParser().parseFromString(
                    '<h1>Plan</h1><p>Fix the login. Then <b>fix</b> the login again.</p>'
                    + '<pre>fix the login</pre><p>Ship it, see https://example.com.</p>'
                    + '<p>Gone <del class="q-del">old words</del> now.</p>', 'text/html');
                const words = wordsOf(doc.body);
                const span = (at) => at
                    && words.slice(at[0], at[1] + 1).map((w) => w.word).join(' ');
                return {
                    words: words.map((w) => w.word).join(' '),
                    first: span(locate(words, 'Fix the login.')),
                    again: span(locate(words, 'Then fix the login again.', 4)),
                    later: span(locate(words, 'fix the login', 5)),
                    link: span(locate(words, 'Ship it, see a link.')),
                    named: span(locate(words, 'A code block. Ship it.')),
                    title: locate(words, 'Release checklist.'),
                    lit: spans(doc, words.slice(4, 11)).map((r) => r.toString()).join('|'),
                };
            }"""
        )
    assert found == {
        "words": (
            "plan fix the login then fix the login again ship it see https example com gone now"
        ),
        "first": "fix the login",
        "again": "then fix the login again",
        "later": "fix the login",
        "link": "ship it see",
        "named": "ship it",
        "title": None,
        "lit": "Then|fix|the login again|Ship it",
    }

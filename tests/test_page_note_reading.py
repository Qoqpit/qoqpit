"""Read aloud in a note's bar, in a browser against a kernel with the fake harness and
stand-ins for the browser's speech: the whole note, its title and then its content, read with
the voice and speed of the settings, its code named and skipped, its pictures left out and a
bare address said as "a link"; the button pressed with a stop icon while it reads; a second
press, Enter again, Esc and its end stop it; a passage, an answer and the voice conversation
take its place and it takes theirs; beside the chat, on the note's own page and on a
telephone; offered only where the browser can speak, and a failure said once."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, ViewportSize, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules
from tests.test_chat_page import create, play
from tests.test_chat_selection_page import SELECT, Scheme, bar, centre
from tests.test_selection_reading_page import FAILING, NO_SPEECH, VOICES_LATER
from tests.test_voice_page import STAND_INS

TITLE = "Release checklist"
CONTENT = (
    "<h1>Release checklist</h1><p>What has to be true before <b>4.2</b> goes out on "
    "<time datetime='2026-12-11'>Friday</time>.</p><h2>Export</h2>"
    "<p>The table fits on one page, see https://example.com/export.</p>"
    "<pre><code>npm run export:pdf</code></pre>"
    "<svg viewBox='0 0 10 10'><text x='1' y='5'>Diagram words</text></svg>"
    "<img alt='A chart' src='data:image/gif;base64,R0lGODlhAQABAAAAACw='>"
    "<table><tr><th>Check</th><th>Owner</th></tr><tr><td>Tests</td><td>Build checks</td></tr>"
    "</table><dl><dt>Owner</dt><dd>The release lead</dd></dl>"
)
SPOKEN = (
    "Release checklist. What has to be true before 4.2 goes out on Friday. Export. The table "
    "fits on one page, see a link. A code block. Check, Owner. Tests, Build checks. "
    "Owner. The release lead."
)
ANSWER = "The export is ready, and the table now fits on one page."
WIDE: ViewportSize = {"width": 1280, "height": 760}
PHONE: ViewportSize = {"width": 390, "height": 844}


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        id = create(serving, "Release notes")
        play(serving, id, Takes("Status?"), Says(ANSWER, usage("r1")), Finishes())
        serving.call("kernel.notes.create", {"title": TITLE, "content": CONTENT, "session": id})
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
    return Opened(context, kernel.address)


def beside(shown: Opened) -> Page:
    """Choose the session and open its note beside the chat (alone on a telephone)."""
    page = shown.page
    if page.locator(".sidebar").is_hidden():
        page.get_by_role("button", name="Show the sidebar").click()
    shown.row("Release notes").locator(".row-main").click()
    if page.locator("#notes .note-tab").is_visible():
        page.locator("#notes .note-tab", has_text=TITLE).click()
    else:
        page.locator("#session-menu").click()
        page.get_by_role("menuitem", name=TITLE).click()
    expect(page.frame_locator("#note iframe").locator("h1")).to_have_text(TITLE)
    page.evaluate("window.__voice.speakFor = 60000")
    return page


def button(page: Page, root: str = "#note") -> Locator:
    return page.locator(f"{root} .note-toolbar .note-read")


def spoken(page: Page) -> Any:
    return page.evaluate("window.__voice.spoken.at(-1)")


def count(page: Page) -> int:
    found: int = page.evaluate("window.__voice.spoken.length")
    return found


def icon(control: Locator) -> str:
    found: str = control.locator("path").first.get_attribute("d") or ""
    return found


def answer_read(page: Page) -> Locator:
    return page.locator("#chat .msg.agent", has_text="export is ready").locator(".voice-read")


def reading(control: Locator) -> None:
    """The button pressed while the note is read, with the stop icon and its tooltip."""
    expect(control).to_have_attribute("aria-pressed", "true")
    expect(control).to_have_attribute("title", "Stop reading the note (Esc)")
    assert icon(control) == "M6 6h12v12H6z"


def resting(control: Locator) -> None:
    expect(control).to_have_attribute("aria-pressed", "false")
    expect(control).to_have_attribute("title", "Read the note aloud")
    assert icon(control) == "M11 5L6 9H3v6h3l5 4z"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_whole_note_is_read_with_the_settings_and_a_second_press_stops_it(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    kernel.call("kernel.settings.set", {"key": "kernel.voiceRate", "value": 1.5})
    shown = opened(browser, kernel, scheme=scheme)
    page = beside(shown)
    tools = page.locator("#note .note-toolbar").get_by_role("button")
    names = tools.evaluate_all("(buttons) => buttons.map((button) => button.ariaLabel)")
    assert names[1:5] == ["Attach to a session", "Read aloud", "Edit", "History"]
    assert page.locator("#note .note-toolbar").evaluate("(bar) => bar.offsetHeight") == 44
    read = button(page)
    resting(read)

    read.click()
    reading(read)
    assert spoken(page) == {"text": SPOKEN, "lang": "en-US", "voice": "Samantha", "rate": 1.5}
    expect(answer_read(page)).to_have_attribute("aria-label", "Read aloud")
    edit = page.locator("#note .note-toolbar [aria-label=Edit]")
    colour = "(node) => getComputedStyle(node).color"
    assert read.evaluate(colour) != edit.evaluate(colour)

    read.click()
    resting(read)
    assert page.evaluate("window.__voice.cancels") >= 1

    read.focus()
    page.keyboard.press("Enter")
    reading(read)
    said = count(page)
    page.keyboard.press("Enter")
    resting(read)
    page.keyboard.press("Space")
    reading(read)
    page.keyboard.press("Space")
    resting(read)
    assert count(page) == said + 1
    assert shown.console == []
    shown.close()


def test_esc_its_end_a_passage_an_answer_and_the_conversation_stop_it_and_it_stops_them(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = beside(shown)
    read = button(page)

    read.click()
    reading(read)
    page.keyboard.press("Escape")
    resting(read)

    read.click()
    answer_read(page).click()
    resting(read)
    expect(answer_read(page)).to_have_attribute("aria-label", "Stop reading")
    assert spoken(page)["text"] == ANSWER
    read.click()
    reading(read)
    expect(answer_read(page)).to_have_attribute("aria-label", "Read aloud")
    assert spoken(page)["text"] == SPOKEN

    body = page.locator("#chat .msg.agent .msg-body", has_text="export is ready")
    centre(body)
    body.evaluate(SELECT, ["table", "page"])
    page.wait_for_timeout(300)
    bar(page).get_by_role("button", name="Read aloud").click()
    resting(read)
    expect(page.locator(".selection-reading")).to_be_visible()
    read.click()
    reading(read)
    expect(page.locator(".selection-reading")).to_be_hidden()

    talk = page.locator(".voice-talk-button")
    talk.click()
    page.get_by_role("button", name="Start talking").click()
    expect(talk).to_have_attribute("aria-pressed", "true")
    resting(read)
    read.click()
    reading(read)
    expect(talk).to_have_attribute("aria-pressed", "false")

    page.keyboard.press("Escape")
    page.evaluate("window.__voice.speakFor = 50")
    read.click()
    resting(read)
    assert spoken(page)["text"] == SPOKEN
    assert shown.console == []
    shown.close()


def test_on_the_notes_own_page_it_reads_the_note_and_esc_stops_it(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel, scheme="dark")
    page = shown.page
    page.locator("#open-notes").click()
    page.locator(".note-row", has_text=TITLE).locator(".note-row-main").click()
    expect(page.frame_locator(".note-page iframe").locator("h1")).to_have_text(TITLE)
    page.evaluate("window.__voice.speakFor = 60000")
    actions = page.locator(".note-page-head .note-tools button")
    names = actions.evaluate_all("(buttons) => buttons.map((button) => button.ariaLabel)")
    assert names[:4] == [None, "Read aloud", "Edit", "History"]
    expect(actions.first).to_have_text("Open beside Release notes")
    read = button(page, ".note-page")
    read.click()
    reading(read)
    assert spoken(page)["text"] == SPOKEN
    page.keyboard.press("Escape")
    resting(read)
    shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_on_a_telephone_it_is_a_44_pixel_button_before_edit(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    shown = opened(browser, kernel, scheme=scheme, size=PHONE)
    page = beside(shown)
    expect(page.locator("#chat")).to_be_hidden()
    read = button(page)
    assert read.evaluate("(node) => [node.offsetWidth, node.offsetHeight]") == [44, 44]
    edit = page.locator("#note .note-toolbar [aria-label=Edit]")
    assert read.evaluate("(node, edit) => node.nextElementSibling === edit", edit.element_handle())
    # The bar keeps one line of the head's height on a telephone, and nothing overflows it.
    line = page.locator("#note .note-toolbar").evaluate(
        """(bar) => [bar.offsetHeight === parseFloat(getComputedStyle(bar).minHeight),
            bar.scrollWidth <= bar.clientWidth]"""
    )
    assert line == [True, True]
    read.click()
    reading(read)
    read.click()
    resting(read)
    shown.close()


def test_it_is_offered_only_where_the_browser_speaks_and_comes_with_a_late_voice(
    browser: Browser, kernel: Served
) -> None:
    silent = opened(browser, kernel, NO_SPEECH)
    page = silent.page
    beside_without_voice(silent)
    expect(button(page)).to_be_hidden()
    silent.close()

    late = opened(browser, kernel, VOICES_LATER)
    page = late.page
    beside_without_voice(late)
    expect(button(page)).to_be_hidden()
    page.evaluate("window.__voicesCome()")
    expect(button(page)).to_be_visible()
    assert page.evaluate("window.__voice.spoken") == []

    kernel.call("kernel.settings.set", {"key": "kernel.voice", "value": False})
    expect(button(page)).to_be_hidden()
    kernel.call("kernel.settings.set", {"key": "kernel.voice", "value": True})
    expect(button(page)).to_be_visible()
    late.close()


def beside_without_voice(shown: Opened) -> None:
    page = shown.page
    shown.row("Release notes").locator(".row-main").click()
    page.locator("#notes .note-tab", has_text=TITLE).click()
    expect(page.frame_locator("#note iframe").locator("h1")).to_have_text(TITLE)


def test_a_failure_to_speak_is_said_once_and_the_next_press_reads(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel, FAILING)
    page = beside(shown)
    read = button(page)
    page.evaluate("window.__failNext()")
    read.click()
    line = page.locator("#note .note-head > .error")
    expect(line).to_have_text("The browser could not read the note aloud (synthesis-failed)")
    resting(read)
    expect(line).to_be_hidden(timeout=7000)

    read.click()
    reading(read)
    expect(line).to_be_hidden()
    shown.close()


def test_the_note_is_said_as_its_title_and_words_without_its_pictures(browser: Browser) -> None:
    with modules(browser) as page:
        said = page.evaluate(
            """async () => {
                const { noteSource } = await import('/note-reading.js');
                const { spokenText } = await import('/voice-model.js');
                const say = (note) => spokenText(noteSource(note), 'en');
                return [
                    say({ title: 'Login plan', content: '<h1>Plan</h1><p>Fix it.</p>' }),
                    say({ title: 'Plan', content: '<h2>plan.</h2><p>Fix it.</p>' }),
                    say({ title: 'A & B', content: '<p>x <script>no()</script>y</p>' }),
                    say({ title: 'Empty', content: '' }),
                ];
            }"""
        )
    assert said == ["Login plan. Plan. Fix it.", "plan. Fix it.", "A & B. x y.", "Empty."]

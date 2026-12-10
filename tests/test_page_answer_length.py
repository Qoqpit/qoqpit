"""The answer length in a browser against a kernel with the fake harness: the chip's menu
with Use default and the four lengths, worked from the keyboard, the choice the session's on
another open page and after a reload, the default of the settings followed by a session
without its own, a typed message asking for its length with a mark under it and a command
going as it was typed, a spoken message carrying the voice's instruction alone, and the
default, Very short until changed, kept in Settings → Default sessions without the note the
agent receives."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.answer_lengths import note
from qoqpit.kernel.voice import BRIEF
from qoqpit.testing.fake_harness import CHANGING, FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_page_compose import STAND_INS, play
from tests.test_page_session_changes import Scheme, opened_on, started
from tests.test_page_sleep import until

SETTING = "kernel.sessions.answerLength"
APPLIES = "For this session, in every window. Voice conversations have their own length."


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness(capabilities=CHANGING)


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_menu_is_worked_from_the_keyboard_and_the_choice_is_the_session_s_everywhere(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Scheme
) -> None:
    started(kernel, harness, "Release notes")
    started(kernel, harness, "Build checks")
    opened = opened_on(browser, kernel, "Release notes", scheme)
    other = opened_on(browser, kernel, "Release notes", scheme)
    page, chip = opened.page, opened.page.locator(".compose-length")
    expect(chip).to_have_attribute("data-length", "veryShort")
    expect(chip).to_have_attribute("aria-label", "Answer length: Very short, up to 500 characters")
    chip.focus()
    page.keyboard.press("Enter")
    menu = page.get_by_role("menu", name="Answer length")
    expect(menu.locator(".menu-heading")).to_have_text("Answer length")
    offered = kernel.call("kernel.answerLengths.list")["options"]
    expect(menu.locator(".menu-row .menu-label")).to_have_text(
        ["Use defaultVery short, from Settings"]
        + [o["label"] + o["about"] for o in offered]
        + ["Read new answers aloudFor this session, in this browser"]
    )
    expect(menu.locator(".menu-text")).to_have_text(APPLIES)
    expect(menu.get_by_role("menuitemradio")).to_have_text("Use defaultVery short, from Settings")
    expect(menu.get_by_role("menuitem", name=re.compile(r"^Regular"))).to_be_focused()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    expect(menu.get_by_role("menuitem", name=re.compile(r"^Short"))).to_be_focused()
    page.keyboard.press("Enter")
    expect(menu).to_be_hidden()
    expect(chip).to_be_focused()
    expect(chip).to_have_attribute("data-length", "short")
    expect(chip).to_have_class(re.compile(r"\bon\b"))
    expect(chip).to_have_attribute("aria-label", "Answer length: Short, up to 800 characters")
    expect(other.page.locator(".compose-length")).to_have_attribute("data-length", "short")

    page.reload()
    opened.row("Release notes").locator(".row-main").click()
    expect(chip).to_have_attribute("data-length", "short")
    chip.click()
    expect(menu.get_by_role("menuitemradio")).to_have_text("ShortUp to 800 characters")
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(chip).to_be_focused()
    opened.row("Build checks").locator(".row-main").click()
    expect(chip).to_have_attribute("data-length", "veryShort")
    opened.close()
    other.close()


def test_a_session_without_its_own_length_follows_the_default_of_the_settings(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Defaults")
    kernel.call("kernel.settings.set", {"key": SETTING, "value": "short"})
    opened = opened_on(browser, kernel, "Defaults")
    page, chip = opened.page, opened.page.locator(".compose-length")
    expect(chip).to_have_attribute("data-length", "short")
    kernel.call("kernel.settings.set", {"key": SETTING, "value": "medium"})
    expect(chip).to_have_attribute("data-length", "medium")
    chip.click()
    menu = page.get_by_role("menu", name="Answer length")
    expect(menu.get_by_role("menuitemradio")).to_have_text("Use defaultMedium, from Settings")
    menu.get_by_role("menuitem", name=re.compile(r"^Regular")).click()
    expect(chip).to_have_attribute("data-length", "regular")
    chip.click()
    menu.get_by_role("menuitem", name="Use default").click()
    expect(chip).to_have_attribute("data-length", "medium")
    until(lambda: kernel.call("kernel.sessions.get", {"id": id}).get("answerLength"), None)
    page.fill(".chat-text", "What changed?")
    page.press(".chat-text", "Enter")
    until(lambda: harness.session(id).received[-1:], [f"What changed?\n\n{note('medium')}"])
    opened.close()


def test_a_typed_message_is_marked_with_its_length_and_a_command_goes_as_typed(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Marked")
    kernel.call("kernel.sessions.setAnswerLength", {"id": id, "length": "veryShort"})
    opened = opened_on(browser, kernel, "Marked")
    page = opened.page
    page.fill(".chat-text", "Summarize the build checks.")
    page.press(".chat-text", "Enter")
    given = f"Summarize the build checks.\n\n{note('veryShort')}"
    until(lambda: harness.session(id).received, [given])
    play(kernel, harness, id, Takes(given), Says("All passed.", usage("r2")), Finishes())
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("All passed.")
    page.fill(".chat-text", "/compact")
    page.press(".chat-text", "Enter")
    until(lambda: harness.session(id).received, [given, "/compact"])

    person = page.locator(".msg.person")
    bodies = person.locator(".msg-body")
    expect(bodies).to_have_text(["Hi", "Summarize the build checks.", "/compact"])
    mark = person.nth(1).locator(".msg-foot .msg-length")
    expect(mark).to_have_text("Very short")
    expect(mark).to_have_attribute(
        "title", "Sent asking for a very short answer, up to 500 characters"
    )
    expect(page.locator(".msg-length")).to_have_count(1)
    foot, time = mark.bounding_box(), person.nth(1).locator(".msg-time").bounding_box()
    assert foot is not None
    assert time is not None
    assert foot["x"] + foot["width"] <= time["x"]
    assert foot["height"] <= person.nth(0).locator(".msg-foot").evaluate("(n) => n.offsetHeight")
    opened.close()


def test_a_spoken_message_carries_the_voice_s_instruction_and_no_length(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Spoken")
    kernel.call("kernel.sessions.setAnswerLength", {"id": id, "length": "short"})
    context = browser.new_context(locale="en-US")
    context.add_init_script(STAND_INS.read_text())
    opened = Opened(context, kernel.address)
    page = opened.page
    opened.row("Spoken").locator(".row-main").click()
    expect(page.locator(".compose-length")).to_have_attribute("data-length", "short")
    page.locator(".voice-talk-button").click()
    page.get_by_role("button", name="Start talking").click()
    talk = page.get_by_role("group", name="Voice conversation with Spoken")
    expect(talk.locator(".voice-step")).to_have_text("Listening…")
    page.evaluate("([text, final]) => window.__voice.hear(text, final)", ["What failed?", True])
    until(lambda: harness.session(id).received, [f"What failed?\n\n{BRIEF}"])
    expect(page.locator(".msg-length")).to_have_count(0)
    opened.close()


WHOLE = """(select) => {
    const style = getComputedStyle(select);
    const pen = document.createElement('canvas').getContext('2d');
    pen.font = style.font;
    const text = pen.measureText(select.selectedOptions[0].text).width;
    return text + parseFloat(style.paddingLeft) + parseFloat(style.paddingRight)
        <= select.clientWidth + 1;
}"""
"""Whether a list shows the whole of its choice."""


def test_settings_keep_the_default_length_very_short_until_changed_and_no_note_is_shown(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    started(kernel, harness, "Settings")
    opened = opened_on(browser, kernel, "Settings")
    page = opened.page
    page.click("#open-settings")
    page.locator(".set-item", has_text="All agents").click()
    body = page.locator("#settings-body")
    expect(body.locator(".set-section").last).to_have_text("Answers")
    chosen = body.get_by_label("Answer length")
    expect(chosen.locator("option")).to_have_text(
        [
            "Regular",
            "Medium · up to 1,500 characters",
            "Short · up to 800 characters",
            "Very short · up to 500 characters",
        ]
    )
    expect(chosen.locator("option:checked")).to_have_text("Very short · up to 500 characters")
    assert chosen.evaluate(WHOLE)
    answers = chosen.locator("xpath=ancestor::div[contains(@class, 'set-card')][1]")
    expect(answers.locator(".set-row")).to_have_count(2)
    expect(answers).not_to_contain_text("What the agent receives")
    expect(answers).not_to_contain_text("Qoqpit added this note")
    reset = answers.locator(".set-reset")
    expect(reset).to_be_hidden()
    chosen.select_option(label="Short · up to 800 characters")
    expect(page.locator("#settings-saved")).to_have_class("set-saved on")
    expect(reset).to_be_visible()
    assert kernel.call("kernel.settings.get", {"key": SETTING})["value"] == "short"
    page.click("#settings-close")
    expect(page.locator(".compose-length")).to_have_attribute("data-length", "short")

    page.click("#open-settings")
    search = page.get_by_role("searchbox", name="Search settings")
    search.fill("answer length")
    expect(page.locator(".set-item", has_text="All agents")).to_be_visible()
    search.fill("")
    page.locator(".set-item", has_text="All agents").click()
    voice = body.locator(".set-row", has_text="Voice conversations")
    expect(voice).to_contain_text(
        "Always ask for two or three short sentences of plain words, to be read aloud."
    )
    expect(voice.get_by_role("button")).to_have_count(0)
    opened.close()

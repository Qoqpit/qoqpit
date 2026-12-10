"""The conversation's ways of listening in the page, against a kernel with the fake harness
and stand-ins for the browser's listening, speaking and tones: the Voice settings of the
conversation, folded under More, the help on its spoken commands in its own menu, the popover
that starts a conversation with the way of listening and the figure's place, both kept for the
session, Manual turns by Space, Esc, and the command to send in Auto."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.voice import BRIEF
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Served, served
from tests.test_chat_page import choose, create
from tests.test_voice_engines_page import shoot_themes
from tests.test_voice_page import hear, more, open_page, voice_page


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    harness = FakeHarness(answer=lambda _: [Says("Gotowe.", usage("r")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def listening(page: Page) -> int:
    return int(page.evaluate("window.__voice.listening().length"))


def test_the_voice_settings_hold_two_engines_and_fold_the_way_of_listening_under_more(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    voice_page(page)

    expect(page.locator(".voice-speaking .set-label")).to_have_text(
        ["Reads aloud", "Woman's voice", "Man's voice", "The conversation speaks with"]
    )
    expect(page.locator(".voice-listening .set-label")).to_have_text(["Writes down"])
    expect(page.locator(".voice-commands")).to_have_count(0)
    expect(page.get_by_role("switch", name="Turn tones")).to_be_hidden()
    more(page)
    expect(page.locator(".voice-more .set-label")).to_have_text(
        [
            "Voice",
            "Speed",
            "Listening language",
            "Listening",
            "Pause before sending",
            "Turn tones",
            "Speak progress",
            "Progress every",
        ]
    )
    modes = page.get_by_role("radiogroup", name="Listening")
    expect(modes.get_by_role("radio", name="Auto")).to_have_attribute("aria-checked", "true")
    pause = page.get_by_label("Pause before sending")
    expect(pause.locator("option:checked")).to_have_text("2 seconds")
    expect(page.get_by_role("switch", name="Turn tones")).to_be_checked()
    expect(page.get_by_role("switch", name="Speak progress")).to_be_checked()
    expect(page.get_by_label("Progress every").locator("option:checked")).to_have_text("45 seconds")

    modes.get_by_role("radio", name="Manual").click()
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    pause.select_option(label="3 seconds")
    page.get_by_role("switch", name="Turn tones").uncheck()
    expect(page.get_by_role("switch", name="Turn tones")).not_to_be_checked()
    page.get_by_role("switch", name="Speak progress").uncheck()
    page.get_by_label("Progress every").select_option(label="1 minute")
    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    voice_page(page)
    more(page)
    expect(modes.get_by_role("radio", name="Manual")).to_have_attribute("aria-checked", "true")
    expect(page.get_by_label("Pause before sending").locator("option:checked")).to_have_text(
        "3 seconds"
    )
    expect(page.get_by_role("switch", name="Turn tones")).not_to_be_checked()
    expect(page.get_by_role("switch", name="Speak progress")).not_to_be_checked()
    expect(page.get_by_label("Progress every").locator("option:checked")).to_have_text("1 minute")
    opened.close()

    settings = {s["key"]: s["value"] for s in kernel.call("kernel.settings.list")["settings"]}
    assert (settings["kernel.voiceMode"], settings["kernel.voicePause"]) == ("manual", 3.0)
    assert settings["kernel.voiceTones"] is False
    assert settings["kernel.voiceProgress"] is False
    assert settings["kernel.voiceProgressEvery"] == 60


def test_a_manual_conversation_chosen_at_its_start_takes_turns_by_space_and_ends_with_esc(
    browser: Browser, kernel: Served
) -> None:
    id = create(kernel, "Release notes")
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, "Release notes")

    page.get_by_role("button", name="Talk to this session").click()
    start = page.get_by_role("dialog", name="Talk to Release notes")
    modes = start.get_by_role("radiogroup", name="Listening")
    places = start.get_by_role("radiogroup", name="Figure")
    expect(modes.get_by_role("radio", name="Auto")).to_have_attribute("aria-checked", "true")
    expect(places.get_by_role("radio", name="Docked")).to_have_attribute("aria-checked", "true")
    expect(start.locator(".voice-start-modes + .voice-start-note")).to_have_text(
        "Manual listens after a tap or Space. Auto listens by itself and sends after a"
        " 2-second pause."
    )
    modes.get_by_role("radio", name="Manual").click()
    start.get_by_role("button", name="Start talking").click()
    expect(start).to_be_hidden()
    assert page.evaluate("document.activeElement.closest('[role=dialog]') === null")
    line = page.locator(".voice")
    expect(line.locator(".voice-step")).to_have_text("Ready")
    expect(line.locator(".voice-keys")).to_have_text("Tap or Space starts your turn · Esc ends")
    assert listening(page) == 0

    page.keyboard.press("Space")
    expect(line.locator(".voice-keys")).to_have_text("Tap or Space sends · Esc ends")
    assert listening(page) == 1
    hear(page, "Opisz eksport", final=True)
    hear(page, "dla strony wydania.", final=True)
    time.sleep(2.5)
    expect(page.locator(".msg.person")).to_have_count(0)
    expect(line.locator(".voice-said")).to_have_text("“Opisz eksport dla strony wydania.”")
    # The orb pulses while it listens; without motion it holds still for the click.
    page.emulate_media(reduced_motion="reduce")
    line.get_by_role("button", name="Send your turn").click()
    expect(page.locator(".msg.person .msg-body")).to_have_text(
        ["Opisz eksport dla strony wydania."]
    )
    expect(line.locator(".voice-step")).to_have_text("Ready")
    assert listening(page) == 0
    spoken = page.evaluate("window.__voice.spoken.length")
    tones = page.evaluate("window.__voice.tones")

    page.locator(".chat-list").focus()
    page.keyboard.press("Escape")
    expect(line).to_be_hidden()

    voice_page(page)
    more(page)
    auto = page.get_by_role("radiogroup", name="Listening").get_by_role("radio", name="Auto")
    expect(auto).to_have_attribute("aria-checked", "true")
    opened.close()

    assert kernel.harness.session(id).received == [f"Opisz eksport dla strony wydania.\n\n{BRIEF}"]
    assert spoken == 1
    assert tones == [660, 880, 587, 440, 740]


def test_the_popover_keeps_both_choices_for_the_session_and_another_starts_as_set(
    browser: Browser, kernel: Served
) -> None:
    create(kernel, "Release notes")
    create(kernel, "Docs refresh")
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, "Release notes")
    page.get_by_role("button", name="Talk to this session").click()
    start = page.get_by_role("dialog", name="Talk to Release notes")
    modes = start.get_by_role("radiogroup", name="Listening")
    places = start.get_by_role("radiogroup", name="Figure")
    modes.get_by_role("radio", name="Manual").click()
    places.get_by_role("radio", name="Floating").click()
    start.get_by_role("button", name="Start talking").click()
    line = page.locator(".voice")
    expect(line).to_have_attribute("data-place", "floating")
    expect(line.locator(".voice-step")).to_have_text("Ready")
    page.keyboard.press("Escape")
    expect(line).to_be_hidden()

    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    choose(page, "Release notes")
    page.get_by_role("button", name="Talk to this session").click()
    expect(modes.get_by_role("radio", name="Manual")).to_have_attribute("aria-checked", "true")
    expect(places.get_by_role("radio", name="Floating")).to_have_attribute("aria-checked", "true")
    start.get_by_role("button", name="Cancel").click()
    page.keyboard.press("Alt+KeyR")
    expect(line.locator(".voice-step")).to_have_text("Ready")
    page.keyboard.press("Escape")
    choose(page, "Docs refresh")
    page.get_by_role("button", name="Talk to this session").click()
    other = page.get_by_role("dialog", name="Talk to Docs refresh")
    expect(
        other.get_by_role("radiogroup", name="Listening").get_by_role("radio", name="Auto")
    ).to_have_attribute("aria-checked", "true")
    expect(
        other.get_by_role("radiogroup", name="Figure").get_by_role("radio", name="Docked")
    ).to_have_attribute("aria-checked", "true")
    opened.close()


def test_in_auto_the_command_to_send_sends_at_once_and_is_never_sent_itself(
    browser: Browser, kernel: Served
) -> None:
    id = create(kernel, "Release notes")
    kernel.call("kernel.settings.set", {"key": "kernel.voicePause", "value": 5.0})
    kernel.call("kernel.settings.set", {"key": "kernel.voiceTones", "value": False})
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, "Release notes")

    page.keyboard.press("Alt+KeyR")
    line = page.locator(".voice")
    expect(line.locator(".voice-keys")).to_have_text("Tap or Space pauses · Esc ends")
    hear(page, "Describe the export for the release page.", final=True)
    expect(line.locator(".voice-keys")).to_have_text("Tap, Space or “Over” sends · Esc ends")
    hear(page, "Over", final=True)
    expect(page.locator(".msg.person .msg-body")).to_have_text(
        ["Describe the export for the release page."]
    )
    expect(line.locator(".voice-step")).to_have_text("Listening…")
    spoken = page.evaluate("window.__voice.spoken.length")
    # Why: the session's row keeps the focus, and a control keeps its own Esc.
    page.locator(".chat-list").focus()
    page.keyboard.press("Escape")
    expect(line).to_be_hidden()
    tones = page.evaluate("window.__voice.tones")
    opened.close()

    assert kernel.harness.session(id).received == [
        f"Describe the export for the release page.\n\n{BRIEF}"
    ]
    assert spoken == 1
    assert tones == []


def test_the_spoken_commands_are_help_in_the_conversation_s_own_menu_in_polish_and_english(
    browser: Browser, kernel: Served
) -> None:
    create(kernel, "Release notes")
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, "Release notes")
    page.get_by_role("button", name="Talk to this session").click()
    page.get_by_role("button", name="Start talking").click()
    line = page.locator(".voice")
    expect(line.locator(".voice-step")).to_have_text("Listening…")

    line.get_by_role("button", name="Conversation menu").click()
    page.get_by_role("menuitem", name="Commands").click()
    guide = page.get_by_role("dialog", name="Spoken commands")
    expect(guide).to_be_visible()
    commands = guide.get_by_role("list", name="Commands").get_by_role("listitem")
    expect(commands.locator(".voice-command-label")).to_have_text(
        ["Send the turn now", "Add to the queue", "Stop", "Go on reading"]
    )
    words = guide.locator(".voice-word")
    expect(words).to_have_text(
        [
            "„Koniec przekazu”",
            "“Over”",
            "„Dodaj jeszcze”",
            "“Add more”",
            "„Zatrzymaj”",
            "„Zatrzymaj przetwarzanie”",
            "“Stop”",
            "“Stop processing”",
            "„Dalej”",
            "“Go on”",
        ]
    )
    languages = words.evaluate_all("(nodes) => nodes.map((node) => node.lang)")
    shoot_themes(page, "commands", "#voice-commands")
    guide.get_by_role("button", name="Close").first.click()
    expect(guide).to_be_hidden()
    expect(line.locator(".voice-step")).to_have_text("Listening…")
    opened.close()

    assert languages == ["pl", "en", "pl", "en", "pl", "pl", "en", "en", "pl", "en"]

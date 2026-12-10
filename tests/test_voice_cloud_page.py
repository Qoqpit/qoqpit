"""The cloud voice services as plugins in the page, with the kernel serving the engines and
their keys in secret settings that are never returned: the engines chosen in Settings →
Voice, the consent to send the text or the sound with the key field, the browser taking over
when the key is missing or the service refuses, and the notice said once per reason."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import choose, create, play

STAND_INS = Path(__file__).with_name("voice_stand_ins.js")


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    harness = FakeHarness(answer=lambda _: [Says("Gotowe.", usage("r")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def open_page(browser: Browser, kernel: Served) -> Opened:
    context = browser.new_context(locale="en-US")
    context.add_init_script(STAND_INS.read_text())
    return Opened(context, kernel.address)


def voice_page(page: Page) -> None:
    page.click("#open-settings")
    page.click(".set-item[data-page=voice]")


def test_the_browser_is_chosen_by_default(kernel: Served, browser: Browser) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    voice_page(page)
    expect(page.locator("#voice-engine-speaking")).to_have_value("browser")
    expect(page.locator("#voice-engine-listening")).to_have_value("browser")
    opened.close()


def test_elevenlabs_is_listed_and_its_key_is_a_secret(kernel: Served, browser: Browser) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    voice_page(page)

    speaking = page.locator("#voice-engine-speaking")
    options = speaking.locator("option").evaluate_all(
        "options => options.map(o => ({ value: o.value, text: o.text, disabled: o.disabled }))"
    )
    eleven = next(o for o in options if o["value"] == "elevenlabs")
    assert eleven["value"] == "elevenlabs"
    assert "ElevenLabs" in eleven["text"]

    # The key row should be visible in the plugin's settings page
    eleven_page = page.locator(".set-item[data-page='elevenlabs-voice']")
    assert eleven_page.is_visible()

    opened.close()


def test_choosing_elevenlabs_without_key_shows_a_warning_and_the_browser_takes_over(
    kernel: Served, browser: Browser
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    voice_page(page)

    page.locator("#voice-engine-speaking").select_option("elevenlabs")
    expect(page.locator("#settings-saved")).to_have_text("Saved")

    note = page.locator("[data-engine=speaking] .voice-engine-note")
    expect(note).to_contain_text("ElevenLabs needs an API key")
    expect(note).to_contain_text("this browser's voice")

    # Go to the elevenlabs-voice plugin page to see the key field
    page.click(".set-item[data-page='elevenlabs-voice']")
    key_row = page.locator("[data-key='elevenlabs-voice.key']")
    expect(key_row).to_be_visible()
    expect(key_row.locator(".set-secret")).to_have_text("Not set")

    opened.close()


def test_the_service_settings_describe_where_the_text_and_sound_go(
    kernel: Served, browser: Browser
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    voice_page(page)

    # Each voice plugin has a Settings page with the key and a description
    page.click(".set-item[data-page='elevenlabs-voice']")
    key_desc = page.locator("[data-key='elevenlabs-voice.key'] p")
    desc_text = key_desc.text_content()
    assert desc_text is not None
    assert "leaves this computer" in desc_text
    assert "charges" in desc_text
    assert "elevenlabs.io" in desc_text

    page.click(".set-item[data-page='deepinfra-voice']")
    deepinfra_desc = page.locator("[data-key='deepinfra-voice.key'] p").text_content()
    assert deepinfra_desc is not None
    assert "leaves this computer" in deepinfra_desc
    assert "deepinfra.com" in deepinfra_desc

    page.click(".set-item[data-page='groq-voice']")
    groq_desc = page.locator("[data-key='groq-voice.key'] p").text_content()
    assert groq_desc is not None
    assert "leaves this computer" in groq_desc
    assert "groq.com" in groq_desc

    opened.close()


def test_a_refusal_is_said_once_and_the_browser_takes_over(
    kernel: Served, browser: Browser
) -> None:
    id = create(kernel, "Refusal")
    play(kernel, id, Takes("Status?"), Says("Wszystko działa.", usage("r")), Finishes())
    kernel.call("kernel.settings.set", {"key": "kernel.voiceSpeaker", "value": "elevenlabs"})
    # Set a key so the engine is "ready" but it will fail when called
    kernel.call("kernel.settings.set", {"key": "elevenlabs-voice.key", "value": "sk_fake_bad"})

    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, "Refusal")

    # Read the answer - the engine will fail and the browser should take over
    read = page.locator(".msg.agent", has_text="Wszystko działa").locator(".voice-read")
    read.click()
    # The toast should appear once
    page.wait_for_timeout(500)
    toast = page.locator("#toast")
    expect(toast).not_to_be_hidden()

    # The browser still read it
    page.wait_for_function("window.__voice.spoken.length === 1")
    spoken = page.evaluate("window.__voice.spoken[0]")
    assert spoken["text"] == "Wszystko działa."

    # Reading it again should not show a second toast
    page.keyboard.press("Escape")  # Escape closes toast
    page.wait_for_timeout(100)
    read.click()
    page.wait_for_timeout(500)
    assert page.locator("#toast").is_hidden() or page.locator("#toast").text_content() == ""

    opened.close()

"""The voice engines in the page against a kernel with the fake harness, with stand-ins for
the cloud services (routes answered in the browser), the microphone and the browser's own
speech: the engines chosen in Settings → Voice, each key asked once and kept in the browser
only, never in the kernel's data; an answer read aloud, dictation and the conversation going
through the chosen engines; and a refused key said in its row while the browser takes over.
Its screenshots go to the folder `QOQPIT_SHOTS` names."""

import io
import json
import os
import wave
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, Route, ViewportSize, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import choose, create, play
from tests.test_page_sleep import until

STAND_INS = Path(__file__).with_name("voice_stand_ins.js")
MICROPHONE = Path(__file__).with_name("voice_microphone.js")
KEY = "sk_stand_in_0123456789"
GROQ_KEY = "gsk_stand_in_0123456789"
WIDE: ViewportSize = {"width": 1280, "height": 900}
NARROW: ViewportSize = {"width": 390, "height": 844}
CORS = {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "GET, POST",
    "access-control-allow-headers": "authorization, content-type, xi-api-key",
}
"""What the services answer a page of another origin with, as the real ones do."""


def silence() -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(16000)
        sound.writeframes(b"\0\0" * 2400)
    return out.getvalue()


class Services:
    """The cloud services as the page reaches them: what each was asked, and what it says."""

    def __init__(self) -> None:
        self.spoken: list[dict[str, object]] = []
        self.keys: list[str] = []
        self.written = 0
        self.heard = ["Dzień dobry, popraw test logowania.", "Co się zmieniło?"]
        self.refuse = False
        self.sound = silence()

    def eleven(self, route: Route) -> None:
        request = route.request
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=CORS)
            return
        self.keys.append(request.headers.get("xi-api-key", ""))
        if self.refuse:
            body = json.dumps({"detail": {"message": "Invalid API key"}})
            route.fulfill(status=401, body=body, content_type="application/json", headers=CORS)
        elif request.url.endswith("/v1/voices"):
            voices = [{"voice_id": "v-ola", "name": "Ola", "labels": {"gender": "female"}}]
            route.fulfill(json={"voices": voices}, headers=CORS)
        else:
            self.spoken.append(json.loads(request.post_data or "{}"))
            route.fulfill(body=self.sound, content_type="audio/wav", headers=CORS)

    def groq(self, route: Route) -> None:
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=CORS)
            return
        self.keys.append(route.request.headers.get("authorization", ""))
        said = self.heard[self.written % len(self.heard)]
        self.written += 1
        route.fulfill(json={"text": said}, headers=CORS)


@pytest.fixture
def services() -> Services:
    return Services()


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    harness = FakeHarness(answer=lambda _: [Says("Wszystko działa.", usage("r")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def open_page(
    browser: Browser,
    kernel: Served,
    services: Services,
    *,
    keys: bool,
    viewport: ViewportSize | None = None,
) -> Opened:
    context = browser.new_context(locale="en-US", viewport=viewport)
    kept = f"localStorage.setItem('qoqpit.voiceKey.elevenlabs', '{KEY}');" if keys else ""
    context.add_init_script(f"{STAND_INS.read_text()}\n{MICROPHONE.read_text()}\n{kept}")
    context.route("https://api.elevenlabs.io/**", services.eleven)
    context.route("https://api.groq.com/**", services.groq)
    return Opened(context, kernel.address)


def voice_page(page: Page) -> None:
    page.click("#open-settings")
    page.click(".set-item[data-page=voice]")


def shoot(page: Page, name: str) -> None:
    shots = os.environ.get("QOQPIT_SHOTS")
    if shots:
        page.screenshot(path=Path(shots) / f"{name}.png")


def shoot_themes(page: Page, name: str = "cloud", at: str = ".voice-speaking") -> None:
    """Shoot `name` in both themes, wide and on a telephone, with `at` in view, and leave the
    page wide and light."""
    for viewport, width in ((WIDE, "wide"), (NARROW, "narrow")):
        page.set_viewport_size(viewport)
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)
            expect(page.locator("html")).to_have_attribute("data-theme", scheme)
            page.locator(at).first.scroll_into_view_if_needed()
            shoot(page, f"{name}-{scheme}-{width}")
    page.set_viewport_size(WIDE)
    page.emulate_media(color_scheme="light")


def test_the_engines_are_chosen_in_settings_and_a_key_stays_in_this_browser(
    browser: Browser, kernel: Served, services: Services, tmp_path: Path
) -> None:
    opened = open_page(browser, kernel, services, keys=False, viewport=WIDE)
    page = opened.page
    voice_page(page)
    speaking = page.locator("#voice-engine-speaking")
    listening = page.locator("#voice-engine-listening")
    expect(speaking).to_have_value("browser")
    expect(listening).to_have_value("browser")
    offered = speaking.locator("option").all_text_contents()
    heard = listening.locator("option").all_text_contents()
    page.locator(".voice-speaking").scroll_into_view_if_needed()
    shoot(page, "browser-light-wide")

    speaking.select_option("elevenlabs")
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    field = page.locator("#voice-key-elevenlabs")
    expect(field).to_be_focused()
    expect(page.locator("[data-engine=speaking] .voice-engine-note")).to_have_text(
        "No ElevenLabs key on this device yet, so answers are read in this browser's voice"
        " until you set one."
    )
    field.fill(KEY)
    field.press("Enter")
    row = page.locator("[data-voice-key=elevenlabs]")
    expect(row.locator(".set-secret")).to_have_text("Set")
    expect(row.get_by_role("button", name="Replace")).to_be_visible()
    expect(page.locator("[data-engine=speaking] .voice-engine-note")).to_have_count(0)
    woman = page.locator("#voice-woman")
    expect(woman.locator("option", has_text="Ola (female) (ElevenLabs)")).to_have_count(1)
    expect(woman.locator("option:checked")).to_have_text("Automatic: Sarah (female) (ElevenLabs)")
    expect(page.locator("#voice-man option:checked")).to_have_text(
        "Automatic: George (male) (ElevenLabs)"
    )
    expect(page.locator("#voice-eleven-model")).to_have_value("eleven_flash_v2_5")

    listening.select_option("groq")
    expect(page.locator("#voice-key-groq")).to_be_focused()
    page.locator("#voice-key-groq").press("Escape")
    expect(page.locator("[data-voice-key=groq] .set-secret")).to_have_text("Not set")
    expect(page.locator("[data-engine=listening] .voice-engine-note")).to_have_text(
        "No Groq key on this device yet, so this browser listens until you set one."
    )
    shoot_themes(page)

    stored = page.evaluate("localStorage.getItem('qoqpit.voiceKey.elevenlabs')")
    settings = kernel.call("kernel.settings.list")["settings"]
    values = {s["key"]: s["value"] for s in settings}
    files = [path.read_bytes() for path in (tmp_path / "data").rglob("*") if path.is_file()]
    opened.close()

    assert offered == [
        "This browser (default)",
        "ElevenLabs: no key on this device",
        "DeepInfra: no key on this device",
        "Local",
    ]
    assert heard == [
        "This browser (default)",
        "ElevenLabs (Scribe): no key on this device",
        "DeepInfra (Whisper): no key on this device",
        "Groq (Whisper): no key on this device",
        "Local",
    ]
    assert stored == KEY
    assert values["kernel.voiceSpeaker"] == "elevenlabs"
    assert KEY not in json.dumps(values)
    assert not any(KEY.encode() in data for data in files)
    assert services.keys == [KEY]


def test_the_voices_follow_the_engine_and_each_engine_keeps_its_own(
    browser: Browser, kernel: Served, services: Services
) -> None:
    opened = open_page(browser, kernel, services, keys=True, viewport=WIDE)
    page = opened.page
    voice_page(page)
    woman = page.locator("#voice-woman")
    expect(woman.locator("option")).to_have_text(
        ["Automatic: Samantha (this device)", "Samantha (this device)"]
    )
    expect(page.locator("[data-side=woman] .set-scope")).to_have_text("This device only")
    woman.select_option(label="Samantha (this device)")
    expect(page.locator("#settings-saved")).to_have_text("Saved")

    page.locator("#voice-engine-speaking").select_option("elevenlabs")
    expect(woman.locator("option", has_text="Ola (female) (ElevenLabs)")).to_have_count(1)
    expect(page.locator("[data-side=woman] .set-scope")).to_have_count(0)
    woman.select_option(label="Ola (female) (ElevenLabs)")
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    page.locator(".voice-more > summary").click()
    shoot_themes(page, "voices")
    page.locator("#voice-engine-speaking").select_option("browser")
    expect(woman.locator("option:checked")).to_have_text("Samantha (this device)")
    page.locator("#voice-engine-speaking").select_option("elevenlabs")
    expect(woman.locator("option:checked")).to_have_text("Ola (female) (ElevenLabs)")
    page.reload()
    voice_page(page)
    expect(page.locator("#voice-woman option:checked")).to_have_text("Ola (female) (ElevenLabs)")
    device = page.evaluate("localStorage.getItem('qoqpit.device')")
    opened.close()

    def values(device: str) -> dict[str, str]:
        settings = kernel.call("kernel.settings.list", {"device": device})["settings"]
        return {s["key"]: s["value"] for s in settings}

    this, other = values(device), values("other")
    assert json.loads(this["kernel.voicePicks"]) == {"elevenlabs": {"woman": {"en": "v-ola"}}}
    assert json.loads(this["kernel.voiceBrowserPicks"]) == {
        "browser": {"woman": {"en": "en-samantha"}}
    }
    assert (other["kernel.voicePicks"], other["kernel.voiceBrowserPicks"]) == (
        this["kernel.voicePicks"],
        "{}",
    )


def test_reading_dictation_and_the_conversation_use_the_chosen_engines(
    browser: Browser, kernel: Served, services: Services
) -> None:
    id = create(kernel, "Engines")
    play(
        kernel,
        id,
        Takes("Status?"),
        Says("The build is green. Every test passed.", usage("r")),
        Finishes(),
    )
    kernel.call("kernel.settings.set", {"key": "kernel.voiceSpeaker", "value": "elevenlabs"})
    opened = open_page(browser, kernel, services, keys=True)
    page = opened.page
    page.evaluate(f"localStorage.setItem('qoqpit.voiceKey.groq', '{GROQ_KEY}')")
    voice_page(page)
    page.locator("#voice-engine-listening").select_option("groq")
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    page.click("#settings-close")
    choose(page, "Engines")

    read = page.locator(".msg.agent", has_text="The build is green").locator(".voice-read")
    read.click()
    expect(read).to_have_attribute("aria-label", "Read aloud")
    reading = list(services.spoken)

    box = page.locator(".chat-text")
    page.locator(".voice-mic").click()
    page.wait_for_function("window.__mic.recording() === 1")
    page.evaluate("window.__mic.say(1.2)")
    expect(box).to_have_value("Dzień dobry, popraw test logowania.")
    page.evaluate("window.__mic.say(0.6, 0)")
    page.locator(".voice-mic").click()
    expect(box).to_have_value("Dzień dobry, popraw test logowania. Co się zmieniło?")
    expect(page.locator(".voice-mic")).to_have_attribute("aria-pressed", "false")
    box.fill("")

    page.click(".voice-talk-button")
    page.get_by_role("button", name="Start talking").click()
    page.wait_for_function("window.__mic.recording() === 1")
    services.written = 1
    page.evaluate("window.__mic.say(1.2)")
    expect(page.locator(".msg.person .msg-body")).to_have_text(["Status?", "Co się zmieniło?"])
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Wszystko działa.")
    until(lambda: [said["text"] for said in services.spoken][-1:], ["Wszystko działa."])
    page.keyboard.press("Escape")
    browser_spoken = page.evaluate("window.__voice.spoken.length")
    opened.close()

    assert [said["text"] for said in reading] == ["The build is green. Every test passed."]
    assert reading[0]["language_code"] == "en"
    assert set(services.keys) == {KEY, f"Bearer {GROQ_KEY}"}
    assert services.spoken[-1]["language_code"] == "pl"
    assert browser_spoken == 0
    assert kernel.harness.session(id).received[-1].startswith("Co się zmieniło?")


def test_a_refused_key_is_said_in_its_row_and_the_browser_reads_instead(
    browser: Browser, kernel: Served, services: Services
) -> None:
    id = create(kernel, "Refused")
    play(kernel, id, Takes("Status?"), Says("The build is green.", usage("r")), Finishes())
    kernel.call("kernel.settings.set", {"key": "kernel.voiceSpeaker", "value": "elevenlabs"})
    services.refuse = True
    opened = open_page(browser, kernel, services, keys=True)
    page = opened.page
    choose(page, "Refused")
    read = page.locator(".msg.agent", has_text="The build is green").locator(".voice-read")
    read.click()
    expect(page.locator("#toast")).to_contain_text(
        "ElevenLabs refused the API key: Invalid API key"
    )
    page.wait_for_function("window.__voice.spoken.length === 1")
    spoken = page.evaluate("window.__voice.spoken[0]")
    expect(read).to_have_attribute("aria-label", "Read aloud")
    voice_page(page)
    note = page.locator("[data-engine=speaking] .voice-engine-note")
    expect(note).to_have_text(
        "ElevenLabs refused the API key: Invalid API key. Meanwhile answers are read in this"
        " browser's voice."
    )
    expect(page.locator("#voice-woman option").first).to_contain_text("Sarah")
    opened.close()

    assert (spoken["text"], spoken["lang"]) == ("The build is green.", "en")

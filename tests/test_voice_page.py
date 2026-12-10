"""Voice in the page against a kernel with the fake harness, with stand-ins for the browser's
listening and speaking: dictation in Polish and English, reading an answer aloud by the
voice of its language and stopping on a key, three hands-free turns of the conversation
mode, and a browser without listening."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.voice import BRIEF
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, regular_answers, served
from tests.test_chat_page import choose, create, play
from tests.test_page_sleep import until

STAND_INS = Path(__file__).with_name("voice_stand_ins.js")
NO_LISTENING = "delete window.SpeechRecognition; delete window.webkitSpeechRecognition;"
ANOTHER_ENGLISH_VOICE = """window.speechSynthesis.getVoices().push({
    voiceURI: 'en-daniel', name: 'Daniel', lang: 'en-GB', localService: true, default: false,
});"""
ENGLISH = """The build is **green**.

```python
print("żółw")
```

| Test | Result |
|------|--------|
| a    | passed |

Details are in [the report](https://example.com/report).
Version 2.1.337 is at 0.05 percent."""
POLISH = "Wszystkie testy przeszły, a raport jest gotowy.\n\n```\nThe card is ready.\n```"
LATE_RESULT = """() => {
    const result = Object.assign([{ transcript: 'Late words' }], { isFinal: true });
    window.__voice.recognitions.at(-1).onresult?.({ resultIndex: 0, results: [result] });
}"""


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness()


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        regular_answers(serving)
        yield serving


def open_page(browser: Browser, kernel: Served, *scripts: str) -> Opened:
    context = browser.new_context(locale="en-US")
    context.add_init_script("\n".join((STAND_INS.read_text(), *scripts)))
    return Opened(context, kernel.address)


def voice_page(page: Page) -> None:
    page.click("#open-settings")
    page.click(".set-item[data-page=voice]")


def more(page: Page) -> None:
    """Unfold More on the Voice page, where the listening language and the rest are."""
    if page.locator(".voice-more").get_attribute("open") is None:
        page.locator(".voice-more > summary").click()


def set_listening(page: Page, language: str) -> None:
    voice_page(page)
    more(page)
    page.get_by_label("Listening language").select_option(language)
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    page.click("#settings-close")


def hear(page: Page, text: str, *, final: bool) -> None:
    page.evaluate("([text, final]) => window.__voice.hear(text, final)", [text, final])


def test_dictation_fills_the_box_in_polish_and_english_and_sends_only_when_asked(
    browser: Browser, kernel: Served
) -> None:
    id = create(kernel, "Dictation")
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, "Dictation")
    box = page.locator(".chat-text")
    mic = page.locator(".voice-mic")

    set_listening(page, "pl-PL")
    mic.click()
    expect(mic).to_have_attribute("aria-pressed", "true")
    hear(page, "Dzień", final=False)
    expect(box).to_have_value("Dzień")
    hear(page, "Dzień dobry, popraw test logowania.", final=True)
    expect(box).to_have_value("Dzień dobry, popraw test logowania.")
    language = page.evaluate("window.__voice.listening().at(-1).lang")
    time.sleep(1.5)
    expect(page.locator(".msg.person")).to_have_count(0)
    mic.click()
    expect(mic).to_have_attribute("aria-pressed", "false")
    box.press("Enter")
    expect(page.locator(".msg.person .msg-body")).to_have_text(
        ["Dzień dobry, popraw test logowania."]
    )

    set_listening(page, "en-US")
    box.fill("Also")
    mic.click()
    hear(page, "check the logout form.", final=True)
    expect(box).to_have_value("Also check the logout form.")
    mic.click()
    box.press("Enter")
    expect(page.locator(".msg.person .msg-body").last).to_have_text("Also check the logout form.")

    assert language == "pl-PL"
    assert page.evaluate("window.__voice.recognitions.at(-1).lang") == "en-US"
    until(
        lambda: kernel.harness.session(id).received,
        ["Dzień dobry, popraw test logowania.", "Also check the logout form."],
    )
    opened.close()


def test_an_answer_is_read_by_the_voice_of_its_language_and_stops_on_a_key(
    browser: Browser, kernel: Served
) -> None:
    id = create(kernel, "Reading")
    play(kernel, id, Takes("Status?"), Says(ENGLISH, usage("r1")), Finishes())
    play(kernel, id, Takes("A po polsku?"), Says(POLISH, usage("r2")), Finishes())
    opened = open_page(browser, kernel)
    page = opened.page
    page.evaluate("window.__voice.speakFor = 60000")
    choose(page, "Reading")
    english = page.locator(".msg.agent", has_text="The build is").locator(".voice-read")
    polish = page.locator(".msg.agent", has_text="Wszystkie testy").locator(".voice-read")

    english.click()
    expect(english).to_have_attribute("aria-label", "Stop reading")
    spoken_english = page.evaluate("window.__voice.spoken.at(-1)")
    page.keyboard.press("Shift")
    expect(english).to_have_attribute("aria-label", "Read aloud")
    stopped_after = page.evaluate("window.__voice.cancelledAt - window.__voice.keyAt")
    polish.click()
    spoken_polish = page.evaluate("window.__voice.spoken.at(-1)")
    polish.click()
    expect(polish).to_have_attribute("aria-label", "Read aloud")

    assert spoken_english == {
        "text": (
            "The build is green. A code block. A table. Details are in the report."
            " Version 2.1.337 is at 0.05 percent."
        ),
        "lang": "en-US",
        "voice": "Samantha",
        "rate": 1,
    }
    assert 0 <= stopped_after < 500
    assert (spoken_polish["voice"], spoken_polish["lang"]) == ("Zosia", "pl-PL")
    assert spoken_polish["text"] == "Wszystkie testy przeszły, a raport jest gotowy. Blok kodu."
    opened.close()


def test_three_turns_of_the_conversation_run_hands_free_and_stop_with_the_session(
    browser: Browser, tmp_path: Path
) -> None:
    answers = iter(
        [
            "The test suite uses Jest. Version 2.1.337 reports 0.05 percent.",
            "Jest gotowe.",
            "OK.\n\n```\nThe build is green.\n```",
        ]
    )
    harness = FakeHarness(answer=lambda _: [Says(next(answers), usage("r")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as kernel:
        id, other = create(kernel, "Talking"), create(kernel, "Elsewhere")
        opened = open_page(browser, kernel, ANOTHER_ENGLISH_VOICE)
        page = opened.page
        choose(page, "Talking")
        voice_page(page)
        more(page)
        page.get_by_label("Listening language").select_option("en-GB")
        man = page.locator("#voice-man")
        expect(man.locator("option", has_text="Daniel")).to_have_count(1)
        man.select_option("en-daniel")
        expect(page.locator("#settings-saved")).to_have_text("Saved")
        page.get_by_label("Listening language").select_option("pl-PL")
        expect(man.locator("option").last).to_have_text("Zosia (this device)")
        page.click("#settings-close")
        page.click(".voice-talk-button")
        page.get_by_role("button", name="Start talking").click()
        line = page.locator(".voice")
        expect(line.locator(".voice-session")).to_have_text("Talking")
        said = ["Co się zmieniło?", "Czy testy przechodzą?", "Dziękuję."]
        for turn, words in enumerate(said, 1):
            expect(line.locator(".voice-step")).to_have_text("Listening…")
            hear(page, words, final=True)
            expect(page.locator(".msg.person .msg-body")).to_have_count(turn)
            expect(page.locator(".msg.agent .msg-body")).to_have_count(turn)
            expect(line.locator(".voice-session")).to_have_text("Talking")
            page.wait_for_function("(n) => window.__voice.spoken.length === n", arg=turn)
        expect(line.locator(".voice-step")).to_have_text("Listening…")
        spoken = page.evaluate("window.__voice.spoken.map((s) => [s.text, s.lang, s.voice])")
        shown = page.locator(".msg.person .msg-body").all_text_contents()

        choose(page, "Elsewhere")
        expect(line).to_be_hidden()
        listening = page.evaluate("window.__voice.listening().length")
        page.evaluate(LATE_RESULT)
        time.sleep(1.5)
        received = kernel.harness.session(id).received
        elsewhere = kernel.harness.session(other).received
        opened.close()

    assert shown == said
    assert received == [f"{words}\n\n{BRIEF}" for words in said]
    assert spoken == [
        ["The test suite uses Jest. Version 2.1.337 reports 0.05 percent.", "en-GB", "Daniel"],
        ["Jest gotowe.", "pl-PL", "Zosia"],
        ["OK. Blok kodu.", "pl-PL", "Zosia"],
    ]
    assert listening == 0
    assert elsewhere == []


def test_stopping_hands_free_resets_the_talk_button_and_allows_restart(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("qoqpit.kernel.core.BUILT_IN", tmp_path / "no-built-ins")
    harness = FakeHarness(answer=lambda _: [Says("Yes.", usage("r1")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as kernel:
        create(kernel, "Talking")
        opened = open_page(browser, kernel)
        page = opened.page
        choose(page, "Talking")
        talk = page.locator(".voice-talk-button")
        line = page.locator(".voice")
        idle_background = talk.evaluate("button => getComputedStyle(button).backgroundColor")

        def expect_talking() -> None:
            page.mouse.move(0, 0)
            expect(line).to_be_visible()
            expect(talk).not_to_have_css("background-color", idle_background)
            expect(talk).to_have_accessible_name("Stop talking")
            expect(talk).to_have_attribute("aria-pressed", "true")
            assert page.evaluate("window.__voice.listening().length") == 1

        def expect_stopped() -> None:
            expect(talk).to_have_accessible_name("Talk to this session")
            expect(talk).to_have_attribute("aria-pressed", "false")
            page.mouse.move(0, 0)
            expect(line).to_be_hidden()
            expect(talk).to_have_css("background-color", idle_background)
            assert page.evaluate("window.__voice.listening().length") == 0

        page.get_by_role("button", name="Talk to this session").click()
        page.get_by_role("button", name="Start talking").click()
        hear(page, "Are you ready?", final=True)
        expect(page.locator(".msg.agent .msg-body")).to_have_text("Yes.")
        expect(line.locator(".voice-step")).to_have_text("Listening…")
        expect_talking()
        line.get_by_role("button", name="End the conversation").click()
        expect_stopped()

        page.get_by_role("button", name="Talk to this session").click()
        page.get_by_role("button", name="Start talking").click()
        expect_talking()
        talk.click()
        expect_stopped()
        opened.close()


PHASE_COLOURS = """(orb) => [
    'ready', 'listening', 'hearing', 'sending', 'thinking', 'speaking',
].map((phase) => {
    const copy = orb.cloneNode(true);
    copy.dataset.phase = phase;
    orb.after(copy);
    const style = getComputedStyle(copy);
    const colours = [style.getPropertyValue('--orb').trim(), style.color];
    copy.remove();
    return colours;
})"""


def test_the_conversation_floats_as_the_cockpits_orb_at_the_bottom_right_of_the_card(
    browser: Browser, tmp_path: Path
) -> None:
    harness = FakeHarness(answer=lambda _: [Says("Yes, it is ready.", usage("r1")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as kernel:
        create(kernel, "Fix login redirect")
        opened = open_page(browser, kernel, "window.__voice.speakFor = 20000;")
        page = opened.page
        page.set_viewport_size({"width": 1440, "height": 900})
        choose(page, "Fix login redirect")
        foot = page.locator("#chat .chat-foot")
        before = foot.bounding_box()
        page.get_by_role("button", name="Talk to this session").click()
        page.get_by_role("button", name="Start talking").click()

        group = page.get_by_role("group", name="Voice conversation with Fix login redirect")
        orb = group.locator(".voice-orb")
        expect(group.locator(".voice-session")).to_have_text("Fix login redirect")
        expect(group.get_by_role("button", name="Mute")).to_be_visible()
        expect(group.get_by_role("button", name="End the conversation")).to_be_visible()
        expect(orb).to_have_attribute("data-phase", "listening")
        expect(group.locator(".voice-step")).to_have_text("Listening…")
        box, card = group.bounding_box(), foot.bounding_box()
        assert before is not None
        assert box is not None
        assert card is not None
        assert card == before
        right, bottom = card["x"] + card["width"], card["y"] + card["height"]
        assert round(box["width"]) == 236
        assert round(right - box["x"] - box["width"]) == 24
        assert round(bottom - box["y"] - box["height"]) == 96
        # Its laid-out size: the listening pulse scales the box drawn by up to 6 per cent.
        assert orb.evaluate("(ball) => [ball.offsetWidth, ball.offsetHeight]") == [104, 104]
        colours = orb.evaluate(PHASE_COLOURS)
        assert [colour for colour, _ in colours] == [
            "#0b41cd",
            "#d4382c",
            "#d4382c",
            "#0b41cd",
            "#8250df",
            "#1a7f37",
        ]
        assert {icon for _, icon in colours} == {"rgb(255, 255, 255)"}
        assert orb.evaluate("orb => getComputedStyle(orb).animationName") == "voice-listen"
        page.emulate_media(reduced_motion="reduce")
        assert orb.evaluate("orb => getComputedStyle(orb).animationName") == "none"

        group.get_by_role("button", name="Mute").click()
        expect(orb).to_have_attribute("data-phase", "ready")
        expect(group.locator(".voice-step")).to_have_text("Muted. Press the ball to talk")
        assert page.evaluate("window.__voice.listening().length") == 0
        orb.click()
        expect(orb).to_have_attribute("data-phase", "listening")
        hear(page, "Is the fix ready", final=False)
        said, step = group.locator(".voice-said"), group.locator(".voice-step")
        expect(said).to_have_text("“Is the fix ready”")
        expect(step).to_be_hidden()
        orb.click()
        expect(page.locator(".msg.agent .msg-body")).to_have_text("Yes, it is ready.")
        expect(orb).to_have_attribute("data-phase", "speaking")
        expect(said).to_have_text("“Yes, it is ready.”")
        opened.close()


def test_on_a_telephone_the_conversation_takes_the_screen_with_mute_and_end_at_the_bottom(
    browser: Browser, kernel: Served
) -> None:
    create(kernel, "Fix login redirect")
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, "Fix login redirect")
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="Talk to this session").click()
    page.get_by_role("button", name="Start talking").click()

    group = page.get_by_role("group", name="Voice conversation with Fix login redirect")
    orb = group.locator(".voice-orb")
    expect(orb).to_be_focused()
    expect(group.locator(".voice-name")).to_have_text("Voice · Fix login redirect")
    hear(page, "and then open a pull request", final=False)
    expect(group.locator(".voice-heard")).to_have_text("“and then open a pull request”")
    expect(group.locator(".voice-step")).to_have_text("Listening…")
    expect(group.locator(".voice-said")).to_be_hidden()
    expect(group.locator(".voice-head").get_by_role("button", name="Mute")).to_be_hidden()
    calls = group.locator(".voice-buttons")
    screen = group.bounding_box()
    assert screen == {"x": 0, "y": 0, "width": 390, "height": 844}
    # Its laid-out size: the listening pulse scales the box drawn by up to 6 per cent.
    assert orb.evaluate("(ball) => [ball.offsetWidth, ball.offsetHeight]") == [220, 220]
    for name in ("Mute", "End the conversation"):
        button = calls.get_by_role("button", name=name).bounding_box()
        assert button is not None
        assert (round(button["width"]), round(button["height"])) == (60, 60)
        assert 844 - 120 < button["y"] + button["height"] <= 844 - 40
    calls.get_by_role("button", name="Mute").click()
    expect(orb).to_have_attribute("data-phase", "ready")
    expect(calls.get_by_role("button", name="Mute")).to_have_attribute("aria-pressed", "true")
    calls.get_by_role("button", name="End the conversation").click()
    expect(group).to_be_hidden()
    assert page.evaluate("window.__voice.listening().length") == 0
    opened.close()


def test_without_listening_the_microphone_is_absent_and_reading_still_works(
    browser: Browser, kernel: Served
) -> None:
    id = create(kernel, "Quiet")
    play(kernel, id, Takes("Status?"), Says("All good.", usage("r1")), Finishes())
    opened = open_page(browser, kernel, NO_LISTENING)
    page = opened.page
    choose(page, "Quiet")

    expect(page.locator(".msg.agent .voice-read")).to_be_visible()
    expect(page.locator(".voice-mic")).to_be_hidden()
    expect(page.locator(".voice-talk-button")).to_be_hidden()
    page.locator(".msg.agent .voice-read").click()
    page.wait_for_function("window.__voice.spoken.length === 1")
    voice_page(page)
    expect(page.locator(".voice-where").first).to_have_text(
        "The microphone is not offered: this browser has no built-in listening."
        " Reading aloud still works."
    )
    opened.close()


def test_the_settings_say_where_the_sound_goes_and_keep_a_voice_for_this_device(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    voice_page(page)

    expect(page.locator(".voice-listening .voice-where")).to_contain_text(
        "sends the sound of your voice to Google's speech service"
    )
    more(page)
    page.get_by_label("Listening language").select_option("pl-PL")
    woman = page.locator("#voice-woman")
    expect(woman.locator("option")).to_have_text(
        ["Automatic: Zosia (this device)", "Zosia (this device)"]
    )
    expect(page.locator("[data-side=woman] .set-scope")).to_have_text("This device only")
    woman.select_option("pl-zosia")
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    page.get_by_role("button", name="Try the woman's voice").click()
    page.wait_for_function("window.__voice.spoken.at(-1)?.voice === 'Zosia'")
    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    voice_page(page)
    expect(page.locator("#voice-woman")).to_have_value("pl-zosia")
    opened.close()


def test_the_voice_settings_and_the_microphone_work_in_the_real_browser_without_stand_ins(
    browser: Browser, kernel: Served
) -> None:
    create(kernel, "Real")
    opened = Opened(browser.new_context(locale="en-US"), kernel.address)
    page = opened.page
    choose(page, "Real")
    for _ in range(2):
        voice_page(page)
        expect(page.locator(".voice-listening .voice-where")).to_contain_text(
            "Google's speech service"
        )
        page.click("#settings-close")
        expect(page.locator("#settings")).not_to_be_visible()

    page.locator(".voice-mic").click()
    expect(page.locator(".voice-mic")).to_have_attribute("aria-pressed", "true")
    page.locator(".voice-mic").click()
    expect(page.locator(".voice-mic")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    opened.close()

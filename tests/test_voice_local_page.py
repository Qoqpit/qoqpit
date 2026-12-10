"""The local voice in the page, with stand-ins for what it installs (tests/local_voice.py)
and for the browser's microphone and speech: chosen in Settings → Voice, it says it is
being installed while the browser reads, then offers its woman's and man's voices; an answer
is read aloud in the woman's voice once the conversation speaks with it, and dictation is
written down by it. Its screenshots go to the folder
`QOQPIT_SHOTS` names, as local-*."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.local_voice import StandIns, stand_ins
from tests.page import Served, served
from tests.test_chat_page import choose, create, play
from tests.test_page_sleep import until
from tests.test_voice_engines_page import NARROW, WIDE, Services, open_page, shoot, voice_page

LOCAL = "Local"


@pytest.fixture
def given(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StandIns:
    made = stand_ins(tmp_path)
    monkeypatch.setenv("QOQPIT_VOICE_HOME", str(made.home))
    monkeypatch.setenv("PATH", f"{made.bin}{os.pathsep}{os.environ['PATH']}")
    return made


@pytest.fixture
def kernel(tmp_path: Path, given: StandIns) -> Iterator[Served]:  # noqa: ARG001 - its environment is the kernel's
    harness = FakeHarness(answer=lambda _: [Says("Wszystko działa.", usage("r")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def to_engines(page: Page) -> None:
    """Scroll to the engines' card, which is drawn again as the engines' list changes."""
    page.evaluate("document.querySelector('.voice-speaking').scrollIntoView()")


def shoot_both(page: Page, name: str) -> None:
    to_engines(page)
    shoot(page, f"local-{name}-light-wide")
    page.emulate_media(color_scheme="dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    shoot(page, f"local-{name}-dark-wide")
    page.set_viewport_size(NARROW)
    to_engines(page)
    shoot(page, f"local-{name}-dark-narrow")
    page.emulate_media(color_scheme="light")
    shoot(page, f"local-{name}-light-narrow")
    page.set_viewport_size(WIDE)


def test_the_local_voice_installs_when_chosen_then_reads_and_writes_down(
    browser: Browser, kernel: Served, given: StandIns
) -> None:
    id = create(kernel, "Local")
    play(
        kernel,
        id,
        Takes("Status?"),
        Says("Dobra robota. Testy przechodzą.", usage("r")),
        Finishes(),
    )
    given.hold.touch()
    opened = open_page(browser, kernel, Services(), keys=False, viewport=WIDE)
    page = opened.page
    voice_page(page)
    speaking = page.locator("#voice-engine-speaking")
    expect(speaking.locator("option", has_text=LOCAL)).to_have_count(1)
    speaking.select_option("local")
    note = page.locator("[data-engine=speaking] .voice-engine-note")
    expect(note).to_contain_text("The local voice is being installed in the background")
    shoot_both(page, "installing")
    given.hold.unlink()
    expect(note).to_have_count(0, timeout=20000)
    woman = page.locator("#voice-woman option:checked")
    expect(woman).to_have_text("Automatic: Emma (woman) (Local)")
    expect(page.locator("#voice-man option:checked")).to_have_text("Automatic: James (man) (Local)")
    side = page.get_by_role("radiogroup", name="The conversation speaks with")
    man = side.get_by_role("radio", name="Man's voice", exact=True)
    expect(man).to_have_attribute("aria-checked", "true")
    side.get_by_role("radio", name="Woman's voice").click()
    expect(page.locator("#settings-saved")).to_have_text("Saved")
    page.locator("#voice-engine-listening").select_option("local")
    expect(page.locator("[data-voice-key]")).to_have_count(0)
    shoot_both(page, "ready")
    page.click("#settings-close")
    choose(page, "Local")

    read = page.locator(".msg.agent", has_text="Dobra robota").locator(".voice-read")
    read.click()
    until(lambda: [line.get("voice") for line in given.log() if "read" in line][:1], ["dorota"])
    expect(read).to_have_attribute("aria-label", "Read aloud")

    box = page.locator(".chat-text")
    page.locator(".voice-mic").click()
    page.wait_for_function("window.__mic.recording() === 1")
    page.evaluate("window.__mic.say(1.2)")
    expect(box).to_have_value("Hello from the local voice.")
    page.locator(".voice-mic").click()
    spoken = page.evaluate("window.__voice.spoken.length")
    opened.close()

    reads = [line for line in given.log() if "read" in line]
    # Why sorted: the second part is asked for while the first is read.
    assert sorted((line["read"], line["language"]) for line in reads) == [
        ("Dobra robota.", "pl"),
        ("Testy przechodzą.", "pl"),
    ]
    assert any("heard" in line for line in given.log())
    assert spoken == 0

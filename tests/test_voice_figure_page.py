"""The voice conversation's figure in the page, against a kernel with the fake harness and
stand-ins for the browser's listening and speaking: started from the talk button's popover in
the place chosen there, docked, floating where the person drags it, or full over the window,
each session keeping its own place, also after a reload; a narrow window always full; Space
on the page doing what a tap on the figure does and Esc ending it; the figure's phase in
words for a screen reader, its motion stopping for less motion; and the popover and the
figure in the light and the dark theme, wide and narrow."""

import os
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, FloatRect, Locator, Page, ViewportSize, expect

from qoqpit.kernel.voice import BRIEF
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, served
from tests.test_chat_page import choose, create
from tests.test_page_sleep import until
from tests.test_voice_page import STAND_INS, hear, open_page

WIDE: ViewportSize = {"width": 1440, "height": 900}
NARROW: ViewportSize = {"width": 390, "height": 844}


def start(page: Page, name: str, place: str | None = None) -> Locator:
    page.get_by_role("button", name="Talk to this session").click()
    popover = page.get_by_role("dialog", name=f"Talk to {name}")
    if place is not None:
        popover.get_by_role("radiogroup", name="Figure").get_by_role("radio", name=place).click()
    popover.get_by_role("button", name="Start talking").click()
    return page.get_by_role("group", name=f"Voice conversation with {name}")


def box(locator: Locator) -> FloatRect:
    found = locator.bounding_box()
    assert found is not None
    return found


def test_the_popover_chooses_the_place_and_each_session_keeps_its_own(
    browser: Browser, tmp_path: Path
) -> None:
    with served(tmp_path / "data", free_port(), FakeHarness()) as kernel:
        create(kernel, "Release notes")
        create(kernel, "Docs refresh")
        opened = open_page(browser, kernel)
        page = opened.page
        page.set_viewport_size(WIDE)
        choose(page, "Release notes")
        talk = page.get_by_role("button", name="Talk to this session")
        talk.click()
        popover = page.get_by_role("dialog", name="Talk to Release notes")
        places = popover.get_by_role("radiogroup", name="Figure")
        expect(places.get_by_role("radio", name="Docked")).to_have_attribute("aria-checked", "true")
        expect(popover).to_contain_text("Kept for this session. A narrow window always uses Full.")
        expect(talk).to_have_attribute("aria-expanded", "true")
        popover.get_by_role("button", name="Cancel").click()
        expect(popover).to_be_hidden()
        expect(talk).to_be_focused()
        assert page.evaluate("window.__voice.listening().length") == 0

        choose(page, "Docs refresh")
        talk.click()
        other = page.get_by_role("dialog", name="Talk to Docs refresh")
        docked = other.get_by_role("radio", name="Docked")
        expect(docked).to_have_attribute("aria-checked", "true")
        docked.focus()
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowRight")
        expect(other.get_by_role("radio", name="Full")).to_be_focused()
        other.get_by_role("button", name="Start talking").click()
        full = page.get_by_role("group", name="Voice conversation with Docs refresh")
        expect(full).to_have_attribute("data-place", "full")
        expect(full.locator(".voice-orb")).to_be_focused()
        assert box(full) == {"x": 0, "y": 0, "width": 1440, "height": 900}
        page.keyboard.press("Escape")
        expect(full).to_be_hidden()

        choose(page, "Release notes")
        talk.click()
        expect(places.get_by_role("radio", name="Docked")).to_have_attribute("aria-checked", "true")
        popover.get_by_role("button", name="Start talking").click()
        group = page.get_by_role("group", name="Voice conversation with Release notes")
        expect(group).to_have_attribute("data-place", "docked")
        opened.close()


def test_the_floating_figure_moves_and_keeps_its_spot_and_a_narrow_window_is_full(
    browser: Browser, tmp_path: Path
) -> None:
    with served(tmp_path / "data", free_port(), FakeHarness()) as kernel:
        create(kernel, "Release notes")
        opened = open_page(browser, kernel)
        page = opened.page
        page.set_viewport_size(WIDE)
        choose(page, "Release notes")
        group = start(page, "Release notes", "Floating")
        expect(group).to_have_attribute("data-place", "floating")
        expect(group.locator(".voice-orb")).to_be_focused()
        grip = group.get_by_role("button", name="Move the conversation")
        expect(grip).to_be_visible()
        card, first = box(page.locator("#chat .chat-view")), box(group)
        assert round(card["x"] + card["width"] - first["x"] - first["width"]) == 24
        head = box(group.locator(".voice-name"))
        x, y = head["x"] + 20, head["y"] + head["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 250, y - 150, steps=5)
        page.mouse.move(x - 500, y - 300, steps=5)
        page.mouse.up()
        moved = box(group)
        assert (round(first["x"] - moved["x"]), round(first["y"] - moved["y"])) == (500, 300)
        grip.focus()
        page.keyboard.press("ArrowLeft")
        page.keyboard.press("Shift+ArrowUp")
        nudged = box(group)
        assert (round(moved["x"] - nudged["x"]), round(moved["y"] - nudged["y"])) == (16, 64)
        page.keyboard.press("Escape")
        expect(group).to_be_hidden()

        page.reload()
        choose(page, "Release notes")
        page.get_by_role("button", name="Talk to this session").click()
        popover = page.get_by_role("dialog", name="Talk to Release notes")
        floating = popover.get_by_role("radio", name="Floating")
        expect(floating).to_have_attribute("aria-checked", "true")
        popover.get_by_role("button", name="Start talking").click()
        expect(group).to_have_attribute("data-place", "floating")
        again = box(group)
        assert (round(again["x"]), round(again["y"])) == (round(nudged["x"]), round(nudged["y"]))
        page.set_viewport_size({"width": 390, "height": 844})
        expect(group).to_have_attribute("data-place", "full")
        assert box(group) == {"x": 0, "y": 0, "width": 390, "height": 844}
        page.set_viewport_size(WIDE)
        expect(group).to_have_attribute("data-place", "floating")
        opened.close()


def test_space_taps_the_figure_esc_ends_it_and_its_phase_is_said_in_words(
    browser: Browser, tmp_path: Path
) -> None:
    harness = FakeHarness(answer=lambda _: [Says("It fits on one page.", usage("r1")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as kernel:
        id = create(kernel, "Release notes")
        opened = open_page(browser, kernel, "window.__voice.speakFor = 60000;")
        page = opened.page
        page.set_viewport_size(WIDE)
        choose(page, "Release notes")
        group = start(page, "Release notes")
        orb, state = group.locator(".voice-orb"), group.get_by_role("status")
        keys = group.locator(".voice-keys")
        expect(group).to_have_attribute("data-place", "docked")
        expect(state).to_have_text("Listening")
        expect(keys).to_have_text("Tap or Space pauses · Esc ends")

        page.locator("#chat .chat-list").focus()
        page.keyboard.press("Space")
        expect(orb).to_have_attribute("data-phase", "ready")
        expect(state).to_have_text("Muted")
        page.keyboard.press("Space")
        expect(state).to_have_text("Listening")
        hear(page, "Describe the export", final=False)
        expect(orb).to_have_attribute("data-phase", "hearing")
        expect(state).to_have_text("Hearing you")
        expect(keys).to_have_text("Tap, Space or “Over” sends · Esc ends")
        assert orb.evaluate("orb => getComputedStyle(orb, '::after').borderTopStyle") == "solid"
        page.emulate_media(reduced_motion="reduce")
        assert orb.evaluate("orb => getComputedStyle(orb).animationName") == "none"
        page.keyboard.press("Space")
        until(lambda: kernel.harness.session(id).received, [f"Describe the export\n\n{BRIEF}"])
        expect(state).to_have_text("Speaking the answer")
        expect(orb).to_have_attribute("data-phase", "speaking")

        box_ = page.locator("#chat .chat-text")
        box_.focus()
        page.keyboard.press("Space")
        page.keyboard.press("Escape")
        expect(box_).to_have_value(" ")
        expect(group).to_be_visible()
        page.locator("#chat .chat-list").focus()
        page.keyboard.press("Escape")
        expect(group).to_be_hidden()
        assert page.evaluate("window.__voice.listening().length") == 0
        opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("size", [WIDE, NARROW], ids=["wide", "narrow"])
def test_the_popover_and_the_figure_look_right_in_both_themes_wide_and_narrow(
    browser: Browser, tmp_path: Path, scheme: Literal["light", "dark"], size: ViewportSize
) -> None:
    """Its screenshots go to the folder `QOQPIT_SHOTS` names, for a person to look at."""
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path / "shots")
    shots.mkdir(parents=True, exist_ok=True)
    width = "wide" if size == WIDE else "narrow"
    harness = FakeHarness(answer=lambda _: [Says("It fits on one page.", usage("r1")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as kernel:
        create(kernel, "Release notes")
        # Why: the orb pulses; a screenshot of a figure that holds still is the same each time.
        context = browser.new_context(
            locale="en-US", color_scheme=scheme, viewport=size, reduced_motion="reduce"
        )
        context.add_init_script(f"{STAND_INS.read_text()}\nwindow.__voice.speakFor = 60000;")
        opened = Opened(context, kernel.address)
        page = opened.page
        if page.locator(".sidebar").is_hidden():
            page.get_by_role("button", name="Show the sidebar").click()
        choose(page, "Release notes")
        page.get_by_role("button", name="Talk to this session").click()
        popover = page.get_by_role("dialog", name="Talk to Release notes")
        expect(popover.get_by_role("radiogroup", name="Listening")).to_be_visible()
        fits: bool = popover.evaluate(
            "(node) => { const box = node.getBoundingClientRect();"
            " return box.left >= 0 && box.right <= innerWidth && box.top >= 0; }"
        )
        page.screenshot(path=shots / f"popover-{scheme}-{width}.png")

        popover.get_by_role("button", name="Start talking").click()
        group = page.get_by_role("group", name="Voice conversation with Release notes")
        orb = group.locator(".voice-orb")
        hear(page, "Describe the export", final=False)
        expect(orb).to_have_attribute("data-phase", "hearing")
        page.mouse.move(size["width"] / 2, 10)
        page.screenshot(path=shots / f"hearing-{scheme}-{width}.png")
        page.keyboard.press("Space")
        expect(orb).to_have_attribute("data-phase", "speaking")
        page.screenshot(path=shots / f"speaking-{scheme}-{width}.png")

        assert fits
        assert opened.console == []
        opened.close()

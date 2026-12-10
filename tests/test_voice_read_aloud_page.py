"""Reading new answers aloud as a switch of each session's chat, in the page against a kernel
with the fake harness and stand-ins for the browser's speech: off for a new session, turned
on in the message field's menu where the answer length is, a quiet mark while it is on, and
kept for that session alone in this browser. Its screenshots go to the folder
`QOQPIT_SHOTS` names, as read-aloud-*."""

import re
from pathlib import Path

from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says
from tests.chats import usage
from tests.kernel import free_port
from tests.page import served
from tests.test_chat_page import choose, create
from tests.test_page_sleep import until
from tests.test_voice_engines_page import NARROW, WIDE, shoot
from tests.test_voice_page import open_page

SWITCH = re.compile(r"^Read new answers aloud")


def shoot_menu(page: Page, switch: Locator) -> None:
    """Shoot the menu with the switch on in both themes, wide and on a telephone."""
    for viewport, width in ((WIDE, "wide"), (NARROW, "narrow")):
        page.set_viewport_size(viewport)
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)
            page.locator(".compose-length").click()
            expect(switch).to_have_attribute("aria-checked", "true")
            shoot(page, f"read-aloud-{scheme}-{width}")
            page.keyboard.press("Escape")
    page.set_viewport_size(WIDE)
    page.emulate_media(color_scheme="light")


def test_new_answers_are_read_aloud_only_in_a_session_whose_chat_turned_it_on(
    browser: Browser, tmp_path: Path
) -> None:
    harness = FakeHarness(answer=lambda _: [Says("Gotowe.", usage("r")), Finishes()])
    with served(tmp_path / "data", free_port(), harness) as kernel:
        create(kernel, "Reading")
        create(kernel, "Quiet")
        opened = open_page(browser, kernel)
        page = opened.page
        choose(page, "Reading")
        mark = page.locator(".compose-read-aloud")
        expect(mark).to_be_hidden()
        page.locator(".compose-length").click()
        menu = page.locator(".menu.length-menu")
        switch = menu.get_by_role("menuitemcheckbox", name=SWITCH)
        expect(switch).to_have_attribute("aria-checked", "false")
        switch.click()
        expect(menu).to_be_hidden()
        expect(mark).to_be_visible()
        expect(mark).to_have_attribute("aria-label", "Read new answers aloud: on. Turn off")
        shoot_menu(page, switch)

        page.fill(".chat-text", "Status?")
        page.press(".chat-text", "Enter")
        until(lambda: page.evaluate("window.__voice.spoken.length"), 1)
        read = page.evaluate("window.__voice.spoken.map((said) => said.text)")
        page.reload()
        expect(page.locator("body")).to_have_attribute("data-connection", "connected")
        choose(page, "Reading")
        expect(mark).to_be_visible()
        choose(page, "Quiet")
        expect(mark).to_be_hidden()
        page.fill(".chat-text", "Status?")
        page.press(".chat-text", "Enter")
        expect(page.locator(".msg.agent .msg-body")).to_have_text("Gotowe.")
        page.locator(".compose-length").click()
        expect(switch).to_have_attribute("aria-checked", "false")
        page.keyboard.press("Escape")
        choose(page, "Reading")
        mark.click()
        expect(mark).to_be_hidden()
        page.locator(".compose-length").click()
        expect(switch).to_have_attribute("aria-checked", "false")
        spoken = page.evaluate("window.__voice.spoken.map((said) => said.text)")
        kept = page.evaluate("localStorage.getItem('qoqpit.readAloud')")
        opened.close()

    assert read == ["Gotowe."]
    assert spoken == []
    assert kept == "[]"

"""The keyboard shortcuts in the page against a kernel with the fake harness: the places by
the session names while their key is held, the views, the session alone and the terminal
alone with the terminal's own keys left to it, the voice, a Polish Mac layout, typing in a
field, and the Keyboard shortcuts page with every control naming its key."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.chats import usage
from tests.head import expect_view, shown_view, view_menu
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.places import own_tmux
from tests.test_chat_page import choose, create, play
from tests.test_page_terminal import screen, shell, start
from tests.test_voice_page import STAND_INS

ON_A_MAC = """Object.defineProperty(Navigator.prototype, 'platform', { get: () => 'MacIntel' });
Object.defineProperty(Navigator.prototype, 'userAgentData', { get: () => undefined });"""
NAMES = ["Fix the login", "Write the notes", "Tidy the build"]


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        for name in NAMES:
            create(serving, name)
        yield serving


def open_page(browser: Browser, kernel: Served, *scripts: str) -> Opened:
    context = browser.new_context(locale="en-US", viewport={"width": 1100, "height": 720})
    context.add_init_script("\n".join((STAND_INS.read_text(), *scripts)))
    return Opened(context, kernel.address)


def press(page: Page, code: str, key: str, **mods: bool) -> bool:
    """Press a key as a keyboard of another layout or system sends it, on the element with
    the focus; whether the page took the key from its target."""
    taken: bool = page.evaluate(
        """([code, key, mods]) => {
            const options = { code, key, bubbles: true, cancelable: true, ...mods };
            const event = new KeyboardEvent('keydown', options);
            (document.activeElement ?? document.body).dispatchEvent(event);
            return event.defaultPrevented;
        }""",
        [code, key, mods],
    )
    return taken


def titles(page: Page, selector: str) -> list[str]:
    found: list[str] = page.locator(selector).evaluate_all("(nodes) => nodes.map((n) => n.title)")
    return found


class Shown:
    """The view the head's views button shows, as `expect` waits for it."""

    def __init__(self, page: Page) -> None:
        self.page = page

    def to_have_text(self, name: str) -> None:
        expect_view(self.page, name)


def view(page: Page) -> Shown:
    return Shown(page)


def offered(page: Page) -> list[str]:
    """The views the head's menu offers, each as its name and key, with the menu closed again."""
    menu = view_menu(page)
    rows = menu.locator(".menu-row")
    expect(rows).to_have_count(4)
    expect(rows.nth(2)).to_have_attribute("aria-keyshortcuts", "Alt+J")
    names, keys = (menu.locator(part).all_text_contents() for part in (".menu-label", ".menu-key"))
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    return [f"{name} ({key})" for name, key in zip(names, keys, strict=True)]


def test_a_held_key_shows_the_places_and_a_number_goes_to_its_session(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, NAMES[0])
    numbers = page.locator(".row .place-key")
    expect(numbers).to_have_count(3)
    expect(numbers.first).to_be_hidden()

    page.keyboard.down("Control")
    expect(numbers).to_have_text(["1", "2", "3"])
    expect(numbers.first).to_be_visible()
    page.keyboard.press("Digit3")
    expect(page.locator("#title")).to_have_text(NAMES[2])
    expect(numbers.first).to_be_visible()
    page.keyboard.up("Control")
    expect(numbers.first).to_be_hidden()
    page.keyboard.press("Control+Digit2")
    expect(page.locator("#title")).to_have_text(NAMES[1])
    page.keyboard.press("Control+Digit9")
    expect(page.locator("#title")).to_have_text(NAMES[1])

    main = opened.row(NAMES[1]).locator(".row-main")
    expect(main).to_have_attribute("title", "Idle (Ctrl+2)")
    expect(main).to_have_attribute("aria-keyshortcuts", "Control+2")
    expect(main).to_have_accessible_name(re.compile(f"^{NAMES[1]}"))
    expect(main).not_to_have_accessible_name(re.compile(r"\s2$"))
    opened.close()


def test_the_views_the_session_alone_and_the_full_terminal_leave_the_terminal_its_keys(
    browser: Browser, tmp_path: Path
) -> None:
    with (
        own_tmux(tmp_path / "data") as socket,
        served(socket.parents[2], free_port(), shell()) as kernel,
    ):
        id = start(kernel, tmp_path / "work")["id"]
        plan = {"title": "Plan", "content": "<p>Plan</p>", "session": id}
        kernel.call("kernel.notes.create", plan)
        opened = open_page(browser, kernel)
        page = opened.page
        choose(page, "Shell")
        expect(shown_view(page)).to_have_attribute(
            "title", "Chat and terminal view (Alt+J). Click to choose another"
        )
        radios = offered(page)
        page.locator("#chat .chat-list").focus()
        page.keyboard.press("Alt+KeyM")
        expect(page.locator("#workspace")).to_have_attribute("data-view", "note")
        expect(page.locator("#notes .note-tab[aria-current=true]")).to_have_text("Plan")
        steps = [
            ("J", "Chat and terminal"),
            ("M", "Chat and note"),
            ("V", "Terminal"),
            ("H", "Chat"),
            ("V", "Chat and terminal"),
            ("G", "Terminal"),
        ]
        for key, name in steps:
            page.keyboard.press(f"Alt+Key{key}")
            view(page).to_have_text(name)
        page.keyboard.press("Alt+KeyK")
        view(page).to_have_text("Chat")
        expect(page.locator("#chat .chat-text")).to_be_focused()

        side = page.locator(".side-top > button.icon")
        expect(side).to_have_attribute("title", "Hide the sidebar (Alt+\\)")
        page.keyboard.press("Alt+Backslash")
        expect(page.locator(".sidebar")).to_be_hidden()
        shown = page.locator(".bar > button.icon").first
        expect(shown).to_have_attribute("aria-pressed", "true")
        expect(shown).to_have_attribute("title", "Show the sidebar (Alt+\\)")
        shown.click()
        expect(page.locator(".sidebar")).to_be_visible()
        expect(side).to_have_attribute("aria-pressed", "false")

        page.keyboard.press("Alt+Digit0")
        expect(page.locator(".sidebar")).to_be_hidden()
        expect(page.locator(".bar")).to_be_hidden()
        expect(page.locator("#chat")).to_be_hidden()
        screen(page).to_contain_text("$")
        expect(page.locator("#terminal .xterm-helper-textarea")).to_be_focused()
        page.keyboard.type("cat -v")
        page.keyboard.press("Enter")
        for key in ["Alt+KeyB", "Alt+KeyF", "Alt+KeyT", "Alt+KeyP", "Control+KeyP"]:
            page.keyboard.press(key)
        page.keyboard.press("Enter")
        screen(page).to_contain_text("^[b^[f^[t^[p^P")
        dictated = press(page, "Backquote", "§")
        page.keyboard.press("Alt+Digit0")
        expect(page.locator(".bar")).to_be_visible()
        view(page).to_have_text("Chat")
        expect(page.locator(".sidebar")).to_be_visible()

        assert radios == [
            "Terminal (Alt+G)",
            "Chat (Alt+H)",
            "Chat and terminal (Alt+J)",
            "Chat and note (Alt+M)",
        ]
        assert dictated is False
        assert page.evaluate("window.__voice.listening().length") == 0
        opened.close()


def test_keys_start_the_conversation_read_the_last_answer_and_dictate(
    browser: Browser, kernel: Served
) -> None:
    id = kernel.call("kernel.sessions.list")["sessions"][0]["id"]
    play(kernel, id, Takes("Status?"), Says("The first answer.", usage("r1")), Finishes())
    play(kernel, id, Takes("And now?"), Says("The build is green.", usage("r2")), Finishes())
    opened = open_page(browser, kernel)
    page = opened.page
    page.evaluate("window.__voice.speakFor = 60000")
    choose(page, NAMES[0])
    reads = page.locator(".voice-read")
    expect(reads).to_have_count(2)
    read_titles = titles(page, ".voice-read")
    mic, talk = page.locator(".voice-mic"), page.locator(".voice-talk-button")
    expect(mic).to_have_attribute("title", "Dictate (§)")
    expect(talk).to_have_attribute("title", "Talk to this session (Alt+R or Alt+§)")

    page.locator("#chat .chat-list").focus()
    page.keyboard.press("Alt+KeyW")
    expect(reads.last).to_have_attribute("aria-label", "Stop reading")
    spoken = page.evaluate("window.__voice.spoken.at(-1).text")
    page.keyboard.press("Alt+KeyW")
    expect(reads.last).to_have_attribute("aria-label", "Read aloud")

    page.locator("#chat .chat-text").focus()
    assert press(page, "Backquote", "§") is True
    expect(mic).to_have_attribute("aria-pressed", "true")
    page.evaluate("window.__voice.hear('Popraw test.', true)")
    expect(page.locator("#chat .chat-text")).to_have_value("Popraw test.")
    press(page, "Backquote", "§")
    expect(mic).to_have_attribute("aria-pressed", "false")

    page.keyboard.press("Alt+KeyR")
    expect(page.locator(".voice")).to_be_visible()
    expect(talk).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Alt+KeyR")
    expect(page.locator(".voice")).to_be_hidden()

    assert read_titles == ["Read aloud", "Read aloud (Alt+W)"]
    assert spoken == "The build is green."
    assert kernel.harness.session(id).received == []
    opened.close()


def test_on_a_polish_mac_layout_the_keys_go_by_their_place_and_letters_stay_typed(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel, ON_A_MAC)
    page = opened.page
    choose(page, NAMES[0])
    expect(opened.row(NAMES[0]).locator(".row-main")).to_have_attribute("title", "Idle (⌘1)")
    expect(page.locator("#new-session")).to_have_attribute("title", "New session (⌥=)")

    press(page, "MetaLeft", "Meta", metaKey=True)
    expect(page.locator(".row .place-key").first).to_be_visible()
    assert press(page, "Digit2", "2", ctrlKey=True) is False
    expect(page.locator("#title")).to_have_text(NAMES[0])
    assert press(page, "Digit2", "2", metaKey=True) is True
    expect(page.locator("#title")).to_have_text(NAMES[1])
    page.evaluate("dispatchEvent(new KeyboardEvent('keyup', { key: 'Meta', code: 'MetaLeft' }))")
    expect(page.locator(".row .place-key").first).to_be_hidden()

    assert press(page, "KeyK", "˚", altKey=True) is True
    box = page.locator("#chat .chat-text")
    expect(box).to_be_focused()
    letters = [press(page, code, key, altKey=True) for code, key in [("KeyL", "ł"), ("KeyP", "π")]]
    press(page, "Comma", "≤", altKey=True)
    expect(page.locator("#settings")).to_be_visible()
    expect(page.locator("#settings-page-title")).to_have_text("General")
    press(page, "Slash", "÷", altKey=True)
    expect(page.locator("#settings-page-title")).to_have_text("Keyboard shortcuts")
    expect(page.locator(".shortcut-intro")).to_contain_text("The keys of a Mac")
    kbd = page.locator(".shortcut-row kbd")
    expect(kbd.first).to_have_text("⌘")
    expect(kbd.nth(1)).to_have_text("1…9")
    press(page, "Slash", "÷", altKey=True)
    expect(page.locator("#settings")).to_be_hidden()

    press(page, "Equal", "≠", altKey=True)
    expect(page.locator("#create-dialog")).to_be_visible()
    page.keyboard.press("Escape")
    press(page, "Backslash", "«", altKey=True)
    expect(page.locator(".sidebar")).to_be_hidden()

    assert letters == [False, False]
    opened.close()


def test_a_key_for_the_page_waits_while_the_person_types_in_another_field(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, NAMES[0])
    row = opened.row(NAMES[0])
    row.hover()
    row.get_by_role("button", name=f"Rename {NAMES[0]}").click()
    field = page.get_by_role("textbox", name=f"New name for {NAMES[0]}")
    expect(field).to_be_focused()
    for key in ["Control+Digit2", "Alt+Comma", "Alt+Equal", "Alt+Backslash"]:
        field.press(key)
    expect(page.locator("#title")).to_have_text(NAMES[0])
    expect(page.locator("#settings")).to_be_hidden()
    expect(page.locator(".sidebar")).to_be_visible()
    field.press("Escape")

    page.click("#new-session")
    folder = page.locator("#create-dialog input[name=folder]")
    folder.press("Alt+Comma")
    folder.press("Control+Digit3")
    expect(page.locator("#settings")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator("#title")).to_have_text(NAMES[0])

    page.locator("#chat .chat-text").press("Alt+Comma")
    expect(page.locator("#settings")).to_be_visible()
    opened.close()


def test_the_shortcuts_page_lists_every_key_and_every_control_names_its_own(
    browser: Browser, kernel: Served
) -> None:
    opened = open_page(browser, kernel)
    page = opened.page
    choose(page, NAMES[0])
    expect(page.locator("#open-settings")).to_have_attribute("title", "Settings (Alt+,)")
    expect(page.locator("#chat .chat-text")).to_have_attribute("aria-keyshortcuts", "Alt+K")
    expect(page.locator("#chat .chat-text")).to_have_attribute("title", "Message (Alt+K)")
    page.locator("#chat .chat-list").focus()
    page.keyboard.press("Alt+Slash")

    expect(page.locator("#settings-page-title")).to_have_text("Keyboard shortcuts")
    expect(page.locator(".shortcut-title")).to_have_text(
        ["Anywhere", "Voice", "Message field", "Selected text in the chat", "Terminal"]
    )
    rows = page.locator(".shortcut-row")
    expect(rows).to_have_count(27)
    link = rows.filter(has_text="Open the link under the pointer")
    expect(link.locator("kbd")).to_have_text(["Ctrl", "click"])
    select = rows.filter(has_text="Select where the program")
    expect(select.locator("kbd")).to_have_text(["Shift", "drag"])
    tabs = rows.filter(has_text="Go to the terminal tab at that place")
    expect(tabs.locator("kbd")).to_have_text(["Alt", "1…9"])
    first = rows.first
    expect(first.locator(".set-label")).to_have_text("Go to the session at that place in the list")
    expect(first.locator("kbd")).to_have_text(["Ctrl", "1…9"])
    talk = rows.filter(has_text="Start or end the conversation")
    expect(talk.locator(".shortcut-keys")).to_have_text("AltRorAlt§")
    page.keyboard.press("Alt+Slash")
    expect(page.locator("#settings")).to_be_hidden()
    opened.close()

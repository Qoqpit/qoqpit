"""Files and pictures attached to a message in a browser, against a kernel with the fake
harness: chosen with Attach, pasted into the field and dropped on the chat, each waiting over
the text as a chip with its kind and size that the keyboard removes; sent with the words as
one message whose paths come first, shown with it; kept over a reload; a file over the limit
or one the computer cannot keep refused with the reason and the text kept; and a file dropped
on the agent's terminal typed there as its path."""

import base64
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, FilePayload, Page, expect

from qoqpit.kernel import attachments
from qoqpit.kernel.places import PlaceState
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says
from qoqpit.testing.places import FakePlace
from tests.chats import usage
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, catch_file_choosers, regular_answers, served, show_sidebar
from tests.places import own_tmux
from tests.test_chat_images import CHART
from tests.test_page_sleep import until
from tests.test_page_terminal import shell, start

NAME = "Release notes"
SUMMARY = "# Release 4.2\n\n11 fixes, 5 features.\n"


@pytest.fixture
def place() -> FakePlace:
    return FakePlace()


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness(answer=lambda _text: [Says("Added both.", usage("r1")), Finishes()])


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness, place: FakePlace) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness, place=place) as serving:
        regular_answers(serving)
        yield serving


def given(harness: FakeHarness) -> list[str]:
    """What the agent of the one session was given, or nothing before it started."""
    return [text for session in harness.sessions.values() for text in session.received]


def opened(browser: Browser, kernel: Served, width: int = 1280) -> Opened:
    params = {"harness": "fake", "place": "fake", "folder": "/work", "name": NAME}
    kernel.call("kernel.sessions.create", params)
    page = Opened(browser.new_context(viewport={"width": width, "height": 760}), kernel.address)
    if width <= 600:
        show_sidebar(page.page)
    page.row(NAME).locator(".row-main").click()
    expect(page.page.locator("#title")).to_have_text(NAME)
    return page


def choose(page: Page, name: str, content: bytes, mime: str) -> None:
    file: FilePayload = {"name": name, "mimeType": mime, "buffer": content}
    page.locator(".attach-chooser").set_input_files(files=[file])


def transfer(page: Page, selector: str, kind: str, name: str, content: bytes) -> None:
    """Paste into, or drop on, `selector` a file as the browser gives one, a picture by its
    `.png` name."""
    mime = "image/png" if name.endswith(".png") else "text/plain"
    page.locator(selector).evaluate(
        """(node, [kind, name, data, mime]) => {
            const bytes = Uint8Array.from(atob(data), (char) => char.charCodeAt(0));
            const transfer = new DataTransfer();
            transfer.items.add(new File([bytes], name, { type: mime }));
            const how = { bubbles: true, cancelable: true };
            if (kind === 'paste') {
                const event = new ClipboardEvent('paste', { clipboardData: transfer, ...how });
                node.dispatchEvent(event);
            } else {
                for (const type of ['dragover', 'drop']) {
                    node.dispatchEvent(new DragEvent(type, { ...how, dataTransfer: transfer }));
                }
            }
        }""",
        [kind, name, base64.b64encode(content).decode(), mime],
    )


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_chosen_file_and_a_pasted_picture_go_with_the_words_paths_first(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: str
) -> None:
    kernel.call("kernel.settings.set", {"key": "kernel.theme", "value": scheme})
    page_opened = opened(browser, kernel)
    page = page_opened.page
    attach = page.locator(".compose-attach")
    expect(attach).to_be_enabled()
    expect(attach).to_have_attribute("title", "Attach a file or fork the conversation")
    attach.click()
    offered = page.get_by_role("menuitem", name=re.compile("^Attach a file"))
    expect(offered).to_have_text("Attach a fileUp to 25 MB a file")
    page.keyboard.press("Escape")
    choose(page, "summary.md", SUMMARY.encode(), "text/markdown")
    transfer(page, ".chat-text", "paste", "checks.png", CHART)
    chips = page.locator(".attach-chip[data-kept]")
    expect(chips).to_have_count(2)
    expect(chips.nth(0)).to_contain_text("summary.md")
    expect(chips.nth(0)).to_contain_text(f"Markdown · {len(SUMMARY)} B")
    expect(chips.nth(1)).to_contain_text("PNG")
    expect(chips.nth(1).locator("img.attach-picture")).to_have_count(1)
    expect(page.locator(".attach-limit")).to_have_text("Up to 25 MB a file")
    for chip in (chips.nth(0), chips.nth(1)):
        assert chip.evaluate("(node) => node.offsetHeight") == 44
    page.locator(".chat-text").fill("Put both under the 4.2 heading.")
    page.locator(".chat-text").press("Enter")

    until(lambda: len(given(harness)), 1)
    (text,) = given(harness)
    first, second, words = text.split(" ", 2)
    assert (first.endswith("/summary.md"), second.endswith("/checks.png")) == (True, True)
    assert first.startswith(f"{FakePlace.LAUNCHES}/")
    assert words == "Put both under the 4.2 heading."
    message = page.locator(".msg.person").last
    expect(message.locator(".msg-body")).to_have_text(words)
    expect(message.locator(".msg-file")).to_contain_text("summary.md")
    expect(message.locator(".msg-image")).to_have_count(1)
    expect(page.locator(".attach-chip")).to_have_count(0)
    expect(page.locator(".compose-attachments")).to_be_hidden()
    page_opened.close()


def test_a_dropped_file_is_removed_from_the_keyboard_and_a_file_alone_is_sent(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    page_opened = opened(browser, kernel)
    page = page_opened.page
    catch_file_choosers(page)
    transfer(page, ".chat-view", "drop", "trace.log", b"Traceback\n")
    transfer(page, ".chat-view", "drop", "notes.txt", b"notes\n")
    expect(page.locator(".attach-chip[data-kept]")).to_have_count(2)
    expect(page.locator(".chat-text")).to_have_attribute(
        "placeholder", "Add a message, or send the files"
    )
    remove = page.get_by_role("button", name="Remove trace.log")
    remove.focus()
    page.keyboard.press("Enter")
    expect(page.locator(".attach-chip")).to_have_count(1)
    expect(page.get_by_role("button", name="Remove notes.txt")).to_be_focused()
    page.locator(".compose-attach").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("menuitem", name=re.compile("^Attach a file"))).to_be_focused()
    with page.expect_file_chooser() as chooser:
        page.keyboard.press("Enter")
    assert chooser.value.is_multiple()
    page.locator(".chat-compose button.send").click()

    until(lambda: len(given(harness)), 1)
    assert given(harness)[0].endswith("/notes.txt")
    expect(page.locator(".msg.person .msg-file")).to_contain_text("notes.txt")
    expect(page.locator(".msg.person .msg-body")).to_be_hidden()
    page_opened.close()


def test_a_reload_keeps_the_files_already_sent(browser: Browser, kernel: Served) -> None:
    page_opened = opened(browser, kernel)
    page = page_opened.page
    choose(page, "summary.md", SUMMARY.encode(), "text/markdown")
    expect(page.locator(".attach-chip[data-kept]")).to_have_count(1)
    page.reload()
    page_opened.row(NAME).locator(".row-main").click()
    expect(page.locator(".attach-chip[data-kept]")).to_contain_text("summary.md")
    page_opened.close()


def test_a_file_over_the_limit_is_refused_with_its_reason_and_the_draft_stays(
    browser: Browser, kernel: Served, harness: FakeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(attachments, "LIMIT", 2048)
    page_opened = opened(browser, kernel)
    page = page_opened.page
    page.locator(".compose-attach").click()
    offered = page.get_by_role("menuitem", name=re.compile("^Attach a file"))
    expect(offered).to_have_text("Attach a fileUp to 2 KB a file")
    page.keyboard.press("Escape")
    page.locator(".chat-text").fill("Here is the chart.")
    choose(page, "summary.md", SUMMARY.encode(), "text/markdown")
    choose(page, "checks-full.png", b"\x89PNG" + b"x" * 4096, "image/png")
    alert = page.get_by_role("alert")
    expect(alert).to_contain_text("checks-full.png is 4 KB. Files up to 2 KB can be attached.")
    expect(alert.get_by_role("button", name="Choose another")).to_be_visible()
    expect(page.locator(".attach-chip[data-kept]")).to_contain_text("summary.md")
    expect(page.locator(".chat-text")).to_have_value("Here is the chart.")
    alert.get_by_role("button", name="Dismiss").click()
    expect(alert).to_be_hidden()
    assert given(harness) == []
    page_opened.close()


def test_a_file_the_computer_cannot_keep_leaves_the_message_unsent(
    browser: Browser, kernel: Served, harness: FakeHarness, place: FakePlace
) -> None:
    page_opened = opened(browser, kernel)
    page = page_opened.page
    place.reachable = PlaceState(reachable=False, reason="the machine is stopped")
    page.locator(".chat-text").fill("Read it.")
    choose(page, "summary.md", SUMMARY.encode(), "text/markdown")
    expect(page.get_by_role("alert")).to_contain_text(
        "summary.md could not be stored on the session's computer: the machine is stopped"
    )
    expect(page.locator(".attach-chip")).to_have_count(0)
    expect(page.locator(".chat-text")).to_have_value("Read it.")
    assert given(harness) == []
    page_opened.close()


def test_at_390_pixels_the_chips_keep_their_height_and_remove_is_a_target(
    browser: Browser, kernel: Served
) -> None:
    page_opened = opened(browser, kernel, width=390)
    page = page_opened.page
    choose(page, "summary.md", SUMMARY.encode(), "text/markdown")
    chip = page.locator(".attach-chip[data-kept]")
    expect(chip).to_have_count(1)
    # Why: the chips are drawn anew as the session's state comes in, so a chip read once may
    # already be gone; each measure is taken again on the chip shown.
    expect(chip).to_have_js_property("offsetHeight", 44)
    remove = chip.locator(".attach-remove")
    expect(remove).to_have_js_property("offsetWidth", 40)
    expect(remove).to_have_js_property("offsetHeight", 40)
    page_opened.close()


def test_a_file_dropped_on_the_agents_terminal_is_typed_there_as_its_path(
    browser: Browser, tmp_path: Path
) -> None:
    with own_tmux(tmp_path / "data"), served(tmp_path / "data", free_port(), shell()) as kernel:
        start(kernel, tmp_path / "work")
        context = browser.new_context(viewport={"width": 1200, "height": 700})
        page_opened = Opened(context, kernel.address)
        page = page_opened.page
        page_opened.row("Shell").locator(".row-main").click()
        view_button(page, "Terminal").click()
        expect(page.locator("#terminal .xterm-rows")).to_contain_text("$")
        pane = "#terminal .terminal-pane:not([hidden])"
        transfer(page, pane, "drop", "checks.png", CHART)
        expect(page.locator("#toast")).to_contain_text(
            "Dropped checks.png: its path is typed at the cursor"
        )
        expect(page.locator("#terminal .xterm-rows")).to_contain_text("checks.png")
        page_opened.close()

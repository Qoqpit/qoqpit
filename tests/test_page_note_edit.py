"""The person's note editor in a browser against a kernel with the fake harness: Edit in the
note's bar, never a click in the note, the toolbar, the save key and Esc, a save after the
note moved on, the editor on the note's own page, New note in a session's notes, and
nothing the note's frame forbids saved from the editor."""

import time

from playwright.sync_api import Browser, FrameLocator, Locator, Page, Route, expect

from qoqpit.testing.places import FakePlace
from tests.messages import key
from tests.page import Opened, Served
from tests.test_page_notes import (
    PLAN_2,
    SECOND,
    choose,
    kernel,
    local,
    open_plan,
    opened,
    session,
    shown,
    slipped_through,
)

__all__ = ["kernel", "local", "opened"]

TOOLS = [
    "Bold",
    "Italic",
    "Heading",
    "Subheading",
    "Paragraph",
    "Bulleted list",
    "Numbered list",
    "Link",
    "Undo",
    "Redo",
    "Cancel",
    "Save",
]


def editing(page: Page, room: str = "#note") -> FrameLocator:
    return page.frame_locator(f"{room} .note-edit-frame")


def edit(page: Page, room: str = "#note") -> Locator:
    """Open the editor from the note's bar, and the editable note once it is ready."""
    page.locator(room).get_by_role("button", name="Edit", exact=True).click()
    body = editing(page, room).locator("body[contenteditable=true]")
    expect(body).to_be_visible()
    return body


def discard(page: Page) -> None:
    page.get_by_role("dialog", name="Discard your changes?").get_by_role(
        "button", name="Discard"
    ).click()


def told(kernel: Served, holder: str, start: str) -> list[str]:
    """What the holder's conversation shows the kernel told it, once it shows anything."""
    deadline = time.monotonic() + 5
    while True:
        chat = kernel.call("kernel.sessions.chat", {"id": holder})
        texts = [e["text"] for e in [*chat["events"], *chat["waiting"]]]
        found = [text for text in texts if text.startswith(start)]
        if found or time.monotonic() > deadline:
            return found
        time.sleep(0.05)


def test_edit_opens_an_editor_in_place_and_the_save_key_keeps_the_persons_version(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    note_id = open_plan(page, kernel)
    shown(page).locator("p", has_text="Fix the redirect.").click()
    expect(page.locator(".note-editor")).to_have_count(0)

    body = edit(page)
    toolbar = page.get_by_role("toolbar", name="Edit Login plan")
    texts = ["", "", "H2", "H3", "", "", "", "", "", "", "Cancel", "Save"]
    expect(toolbar.get_by_role("button")).to_have_text(texts)
    for name in TOOLS:
        expect(toolbar.get_by_role("button", name=name, exact=True)).to_be_visible()
    expect(toolbar.get_by_role("button", name="Bold")).to_have_attribute("title", "Bold (Ctrl+B)")
    expect(toolbar.get_by_role("button", name="Save")).to_have_attribute("title", "Save (Ctrl+S)")
    expect(page.locator("#note .note-frame")).to_be_hidden()
    expect(page.locator("#note .note-actions")).to_be_hidden()
    expect(page.locator("#note .note-edit-frame")).to_have_attribute("sandbox", "allow-same-origin")

    body.locator("p", has_text="Read the login code.").dblclick(position={"x": 5, "y": 5})
    toolbar.get_by_role("button", name="Bold").click()
    expect(body.locator("b")).to_have_text("Read")
    body.locator("p", has_text="Fix the redirect.").click()
    page.keyboard.press("End")
    page.keyboard.type(" Today.")
    page.keyboard.press("Alt+KeyH")
    expect(page.locator("#views button[aria-checked=true]")).to_have_text("Note")
    page.keyboard.press("Control+s")

    expect(page.locator(".note-editor")).to_have_count(0)
    expect(page.locator(".note-about")).to_contain_text("Version 2 · written by you")
    expect(shown(page).locator("p", has_text="Today.")).to_have_text("Fix the redirect. Today.")
    expect(shown(page).locator("ins.q-ins", has_text="Today.")).to_be_visible()
    expect(page.locator("#note").get_by_role("button", name="Edit", exact=True)).to_be_focused()
    saved = kernel.call("kernel.notes.get", {"id": note_id})
    assert (saved["version"], saved["writer"], saved["person"]) == (2, None, True)
    assert saved["content"].startswith("<h1>Plan</h1><p><b>Read</b> the login code.</p>")
    assert "<circle " in saved["content"]
    assert "contenteditable" not in saved["content"]
    assert told(kernel, session(kernel, "Planner"), "[The person changed") == [
        (
            '[The person changed the note "Login plan" (login-plan); it is at version 2. Show '
            'it with "$QOQPIT_MESSAGES/qoqpit-note" show login-plan before you write it again.]'
        )
    ]


def test_esc_cancels_at_once_when_nothing_changed_and_after_asking_when_something_did(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    note_id = open_plan(page, kernel)
    edit(page)
    page.keyboard.press("Escape")
    expect(page.locator(".note-editor")).to_have_count(0)
    expect(page.locator("#note").get_by_role("button", name="Edit", exact=True)).to_be_focused()

    body = edit(page)
    body.locator("h1").click()
    page.keyboard.press("End")
    page.keyboard.type(" draft")
    page.keyboard.press("Escape")
    ask = page.get_by_role("dialog", name="Discard your changes?")
    expect(ask).to_be_visible()
    expect(ask.get_by_role("button", name="Keep editing")).to_be_focused()
    page.keyboard.press("Escape")
    expect(ask).to_be_hidden()
    expect(body).to_be_focused()
    expect(body.locator("h1")).to_have_text("Plan draft")

    page.keyboard.press("Escape")
    ask.get_by_role("button", name="Discard").click()
    expect(page.locator(".note-editor")).to_have_count(0)
    expect(shown(page).locator("h1")).to_have_text("Plan")
    assert kernel.call("kernel.notes.get", {"id": note_id})["version"] == 1


def test_a_save_after_the_note_moved_on_keeps_the_persons_or_reads_the_other(
    opened: Opened, kernel: Served, local: FakePlace
) -> None:
    page = opened.page
    note_id = open_plan(page, kernel)
    agent = key(local, session(kernel, "Planner"))
    body = edit(page)
    body.locator("h1").click()
    page.keyboard.press("End")
    page.keyboard.type(" mine")
    kernel.call("kernel.notes.write", {"id": note_id, "content": PLAN_2, "base": 1, "key": agent})
    expect(page.locator(".note-about")).to_contain_text("Version 2 · written by Planner")
    page.keyboard.press("Control+s")

    conflict = page.locator(".note-conflict")
    expect(conflict).to_have_attribute("role", "alert")
    expect(conflict).to_contain_text(
        "This note changed while you edited it: version 2 was written by Planner"
    )
    conflict.get_by_role("button", name="Keep mine as the newest").click()
    expect(page.locator(".note-editor")).to_have_count(0)
    expect(page.locator(".note-about")).to_contain_text("Version 3 · written by you")
    kept = kernel.call("kernel.notes.get", {"id": note_id})
    assert "<h1>Plan mine</h1>" in kept["content"]
    assert "Write a test." not in kept["content"]
    assert kernel.call("kernel.notes.get", {"id": note_id, "version": 2})["content"] == PLAN_2

    body = edit(page)
    body.locator("h1").click()
    page.keyboard.type("x")
    kernel.call("kernel.notes.write", {"id": note_id, "content": PLAN_2, "base": 3, "key": agent})
    page.locator("#note").get_by_role("button", name="Save").click()
    conflict.get_by_role("button", name="Drop mine and read version 4").click()
    expect(page.locator(".note-editor")).to_have_count(0)
    expect(shown(page).locator("p", has_text="Write a test.")).to_be_visible()
    assert kernel.call("kernel.notes.get", {"id": note_id})["version"] == 4


def test_the_note_is_edited_on_its_own_page_too_and_an_edit_left_open_is_given_back(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    note_id = open_plan(page, kernel)
    body = edit(page)
    body.locator("h1").click()
    page.keyboard.press("End")
    page.keyboard.type(" kept")
    choose(page, "Reviewer")
    choose(page, "Planner")
    page.locator("#views button", has_text="Note").click()
    body = edit(page)
    expect(page.locator("#note .note-edit-hint")).to_have_text("Your unsaved changes are back.")
    expect(body.locator("h1")).to_have_text("Plan kept")
    page.keyboard.press("Escape")
    discard(page)

    page.locator("#open-notes").click()
    page.locator(".note-row", has_text="Login plan").locator(".note-row-main").click()
    body = edit(page, ".note-page")
    body.locator("h1").click()
    page.keyboard.press("End")
    page.keyboard.type(" alone")
    page.keyboard.press("Control+s")
    expect(page.locator(".note-page .note-editor")).to_have_count(0)
    expect(page.locator(".note-page-head")).to_contain_text("Version 2 · written by you")
    expect(page.frame_locator(".note-page-frame").locator("h1")).to_have_text("Plan alone")
    assert kernel.call("kernel.notes.get", {"id": note_id})["person"] is True


def test_new_note_starts_an_empty_note_the_session_holds_and_its_agent_is_told_of(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    choose(page, "Planner")
    page.get_by_role("navigation", name="Notes").get_by_role("button", name="New note").click()
    dialog = page.get_by_role("dialog", name="New note")
    expect(dialog).to_have_accessible_description(
        "Planner holds the new note, and its agent is told it exists."
    )
    expect(dialog.get_by_role("textbox", name="Title")).to_be_focused()
    page.keyboard.type("Release checks")
    page.keyboard.press("Enter")

    expect(dialog).to_be_hidden()
    expect(page.locator("#notes .note-tab[aria-current=true]")).to_have_text("Release checks")
    expect(shown(page).locator("h1")).to_have_text("Release checks", timeout=SECOND)
    expect(page.locator(".note-about")).to_contain_text("Version 1 · written by you")
    planner = session(kernel, "Planner")
    (note,) = kernel.call("kernel.notes.list", {"session": planner})["notes"]
    assert (note["id"], note["holders"], note["person"]) == ("release-checks", [planner], True)
    assert told(kernel, planner, "[The person started") == [
        (
            '[The person started the note "Release checks" (release-checks) for this session. '
            'Show it with "$QOQPIT_MESSAGES/qoqpit-note" show release-checks before you write it.]'
        )
    ]
    assert told(kernel, session(kernel, "Reviewer"), "[The person") == []


def test_nothing_the_notes_frame_forbids_is_saved_from_the_editor(
    browser: Browser, kernel: Served
) -> None:
    opened = Opened(browser.new_context(color_scheme="dark"), kernel.address)
    page = opened.page
    reached: list[str] = []

    def outside(route: Route) -> None:
        reached.append(route.request.url)
        route.abort()

    opened.context.route("https://example.com/**", outside)
    choose(page, "Planner")
    sly = (
        "<h1>Sly</h1><script>parent.document.body.dataset.pwned = 'script'</script>"
        "<img src='https://example.com/x.png' onerror=\"parent.document.body.dataset.pwned='img'\">"
        "<p style=\"background:url('https://example.com/b.png')\">Text</p>"
    )
    slipped_through(kernel, session(kernel, "Planner"), sly)
    page.locator("#notes .note-tab").click()
    expect(shown(page).locator("h1")).to_have_text("Sly")
    body = edit(page)
    body.locator("p").click()
    body.evaluate(
        """(body) => {
            const data = new DataTransfer();
            data.setData('text/html', '<img src="https://example.com/p.png"><b>pasted</b>');
            data.setData('text/plain', 'pasted');
            body.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true }));
        }"""
    )
    expect(body.locator("p")).to_contain_text("pasted")
    expect(body.locator("img[src*='p.png'], b")).to_have_count(0)
    page.keyboard.press("Control+s")

    alert = page.locator("#note .note-edit-error")
    expect(alert).to_contain_text("The note was not saved: a note may not hold an outside image")
    expect(alert).to_contain_text("a style that loads 'https://example.com/b.png'")
    expect(page.locator(".note-editor")).to_have_count(1)
    note = kernel.call("kernel.notes.get", {"id": "sly"})
    assert (note["version"], note["content"]) == (1, sly)
    page.wait_for_timeout(300)
    assert page.locator("body").get_attribute("data-pwned") is None
    assert reached == []
    page.keyboard.press("Escape")
    discard(page)

    open_plan(page, kernel)
    body = edit(page)
    body.evaluate(
        """(body) => {
            const script = document.createElement('script');
            script.textContent = "parent.document.body.dataset.pwned = 'saved'";
            body.querySelector('p').append(script);
            body.querySelector('h1').setAttribute('onclick', 'alert(1)');
            body.querySelector('h1').append(' safe');
        }"""
    )
    page.keyboard.press("Control+s")
    expect(page.locator(".note-about")).to_contain_text("Version 2 · written by you")
    saved = kernel.call("kernel.notes.get", {"id": "login-plan"})["content"]
    assert "<h1>Plan safe</h1>" in saved
    assert "script" not in saved
    assert "onclick" not in saved
    assert page.locator("body").get_attribute("data-pwned") is None
    blocked = ("Content Security", "sandboxed")
    assert [line for line in opened.console if not any(why in line for why in blocked)] == []
    opened.close()

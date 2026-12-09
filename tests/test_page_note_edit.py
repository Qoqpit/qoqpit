"""The person's note editor in a browser against a kernel with the fake harness: Edit in the
note's bar, never a click in the note, the toolbar, the save key and Esc, a save after the
note moved on, a late answer to a save never closing the note edited since, the editor on
the note's own page, New note in a session's notes, and nothing the note's frame forbids
saved from the editor."""

import json
import re
import time
from dataclasses import dataclass

from playwright.sync_api import (
    Browser,
    FrameLocator,
    Locator,
    Page,
    Route,
    WebSocketRoute,
    expect,
)

from qoqpit.testing.places import FakePlace
from tests.head import head_item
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
    view,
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
    expect(toolbar.get_by_role("button", name="Save", exact=True)).to_have_attribute(
        "title", "Save (Ctrl+S)"
    )
    expect(page.locator("#note .note-frame")).to_be_hidden()
    for tool in ("Edit", "History", "Save as PDF"):
        expect(page.locator("#note").get_by_role("button", name=tool, exact=True)).to_be_disabled()
    expect(toolbar.locator(".note-edit-mode")).to_have_text("Editing")
    bar = toolbar.evaluate("(bar) => bar.getBoundingClientRect().height")
    assert bar == 44
    expect(page.locator("#note .note-edit-frame")).to_have_attribute("sandbox", "allow-same-origin")

    body.locator("p", has_text="Read the login code.").dblclick(position={"x": 5, "y": 5})
    toolbar.get_by_role("button", name="Bold").click()
    expect(body.locator("b")).to_have_text("Read")
    body.locator("p", has_text="Fix the redirect.").click()
    page.keyboard.press("End")
    page.keyboard.type(" Today.")
    page.keyboard.press("Alt+KeyH")
    expect(page.locator("#workspace")).to_have_attribute("data-view", "note")
    page.keyboard.press("Control+s")

    expect(page.locator(".note-editor")).to_have_count(0)
    expect(page.locator(".note-about")).to_have_attribute(
        "title", re.compile("^Version 2 · written by you · ")
    )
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
    expect(page.locator(".note-about")).to_have_attribute(
        "title", re.compile("^Version 2 · written by Planner · ")
    )
    page.keyboard.press("Control+s")

    conflict = page.locator(".note-conflict")
    expect(conflict).to_have_attribute("role", "alert")
    expect(conflict).to_contain_text(
        "This note changed while you edited it: version 2 was written by Planner"
    )
    conflict.get_by_role("button", name="Keep mine as the newest").click()
    expect(page.locator(".note-editor")).to_have_count(0)
    expect(page.locator(".note-about")).to_have_attribute(
        "title", re.compile("^Version 3 · written by you · ")
    )
    kept = kernel.call("kernel.notes.get", {"id": note_id})
    assert "<h1>Plan mine</h1>" in kept["content"]
    assert "Write a test." not in kept["content"]
    assert kernel.call("kernel.notes.get", {"id": note_id, "version": 2})["content"] == PLAN_2

    body = edit(page)
    body.locator("h1").click()
    page.keyboard.type("x")
    kernel.call("kernel.notes.write", {"id": note_id, "content": PLAN_2, "base": 3, "key": agent})
    page.locator("#note").get_by_role("button", name="Save", exact=True).click()
    conflict.get_by_role("button", name="Drop mine and read version 4").click()
    expect(page.locator(".note-editor")).to_have_count(0)
    expect(shown(page).locator("p", has_text="Write a test.")).to_be_visible()
    assert kernel.call("kernel.notes.get", {"id": note_id})["version"] == 4


@dataclass
class HeldSave:
    """The wire between the page and the kernel, holding the answer to the person's next
    save until `release`."""

    held: tuple[WebSocketRoute, str | bytes] | None = None
    holding: bool = True

    def route(self, socket: WebSocketRoute) -> None:
        kernel = socket.connect_to_server()
        waited: set[object] = set()

        def request(message: str | bytes) -> None:
            call = json.loads(message)
            if self.holding and call.get("method") == "kernel.notes.write":
                waited.add(call["id"])
                self.holding = False
            kernel.send(message)

        def reply(message: str | bytes) -> None:
            if json.loads(message).get("id") in waited:
                self.held = (socket, message)
            else:
                socket.send(message)

        socket.on_message(request)
        kernel.on_message(reply)

    def wait(self, page: Page) -> None:
        """Wait until the answer to the save is held."""
        deadline = time.monotonic() + 5
        while self.held is None:
            assert time.monotonic() < deadline, "the save was not sent"
            page.wait_for_timeout(20)

    def release(self) -> None:
        assert self.held is not None
        socket, message = self.held
        socket.send(message)


def type_at_end(page: Page, body: Locator, text: str) -> None:
    body.locator("h1").click()
    page.keyboard.press("End")
    page.keyboard.type(text)


def two_notes_on_a_held_wire(browser: Browser, kernel: Served) -> tuple[Opened, HeldSave, Locator]:
    """The page on a wire that holds the next save, with Planner's Login plan open and its
    Release checks beside it; the notes' bar."""
    wire = HeldSave()
    context = browser.new_context()
    context.route_web_socket("**/api/v1/ws", wire.route)
    opened = Opened(context, kernel.address)
    open_plan(opened.page, kernel)
    checks = {"title": "Release checks", "content": "<h1>Checks</h1><p>Run the tests.</p>"}
    kernel.call("kernel.notes.create", {**checks, "session": session(kernel, "Planner")})
    tabs = opened.page.get_by_role("navigation", name="Notes")
    expect(tabs.get_by_role("button", name="Release checks")).to_be_visible()
    return opened, wire, tabs


def test_a_late_answer_to_a_save_leaves_the_note_edited_since_open(
    browser: Browser, kernel: Served
) -> None:
    opened, wire, tabs = two_notes_on_a_held_wire(browser, kernel)
    page = opened.page
    type_at_end(page, edit(page), " saved")
    page.keyboard.press("Control+s")
    wire.wait(page)
    tabs.get_by_role("button", name="Release checks").click()
    expect(shown(page).locator("h1")).to_have_text("Checks")
    other = edit(page)
    type_at_end(page, other, " mine")
    wire.release()

    page.wait_for_timeout(300)
    expect(page.locator("#note .note-editor")).to_have_count(1)
    expect(other.locator("h1")).to_have_text("Checks mine")
    assert kernel.call("kernel.notes.get", {"id": "login-plan"})["version"] == 2
    page.keyboard.press("Control+s")
    expect(page.locator(".note-editor")).to_have_count(0)
    expect(shown(page).locator("h1")).to_have_text("Checks mine")
    checks = kernel.call("kernel.notes.get", {"id": "release-checks"})
    assert (checks["version"], checks["person"]) == (2, True)

    tabs.get_by_role("button", name="Login plan").click()
    expect(shown(page).locator("h1")).to_have_text("Plan saved")
    edit(page)
    expect(page.locator("#note .note-edit-hint")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator(".note-editor")).to_have_count(0)
    opened.close()


def test_a_late_answer_to_a_save_bases_the_same_note_opened_again_on_the_saved_version(
    browser: Browser, kernel: Served
) -> None:
    opened, wire, tabs = two_notes_on_a_held_wire(browser, kernel)
    page = opened.page
    type_at_end(page, edit(page), " again")
    page.keyboard.press("Control+s")
    wire.wait(page)
    tabs.get_by_role("button", name="Release checks").click()
    tabs.get_by_role("button", name="Login plan").click()
    body = edit(page)
    expect(page.locator("#note .note-edit-hint")).to_have_text("Your unsaved changes are back.")
    expect(body.locator("h1")).to_have_text("Plan again")
    wire.release()

    expect(page.locator("#note .note-edit-hint")).to_be_hidden()
    expect(page.locator(".note-about")).to_have_attribute(
        "title", re.compile("^Version 2 · written by you · ")
    )
    expect(page.locator("#note .note-editor")).to_have_count(1)
    type_at_end(page, body, " more")
    page.keyboard.press("Control+s")
    expect(page.locator(".note-editor")).to_have_count(0)
    expect(page.locator(".note-conflict")).to_have_count(0)
    kept = kernel.call("kernel.notes.get", {"id": "login-plan"})
    assert (kept["version"], kept["person"]) == (3, True)
    assert "<h1>Plan again more</h1>" in kept["content"]
    opened.close()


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
    view(page, "Note")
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
    expect(page.locator(".note-page .note-about")).to_have_attribute(
        "title", re.compile("^Version 2 · written by you · ")
    )
    expect(page.frame_locator(".note-page-frame").locator("h1")).to_have_text("Plan alone")
    assert kernel.call("kernel.notes.get", {"id": note_id})["person"] is True


def test_new_note_starts_an_empty_note_the_session_holds_and_its_agent_is_told_of(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    choose(page, "Planner")
    head_item(page, "New note…")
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
    expect(page.locator(".note-about")).to_have_attribute(
        "title", re.compile("^Version 1 · written by you · ")
    )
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
    expect(page.locator(".note-about")).to_have_attribute(
        "title", re.compile("^Version 2 · written by you · ")
    )
    saved = kernel.call("kernel.notes.get", {"id": "login-plan"})["content"]
    assert "<h1>Plan safe</h1>" in saved
    assert "script" not in saved
    assert "onclick" not in saved
    assert page.locator("body").get_attribute("data-pwned") is None
    blocked = ("Content Security", "sandboxed")
    assert [line for line in opened.console if not any(why in line for why in blocked)] == []
    opened.close()

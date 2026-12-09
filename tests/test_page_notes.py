"""Notes in a browser against a kernel with the fake harness: a note an agent's command
creates shown beside its session's chat under its bar of one line, a rewrite marked with a
banner that names who made it until it has been open, a note held by two sessions, and a note
drawn safely in the light and the dark theme."""

import json
import re
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, FrameLocator, Page, Route, expect

from qoqpit.kernel import notes as note_store
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE, IDENTITY
from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.note_records import Note, NoteChanged, info
from qoqpit.kernel.notes import NOTES_CHANGED
from qoqpit.kernel.session_records import now
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, place
from tests.page import Opened, Served, served
from tests.sessions import create
from tests.test_message_command import shell

SECOND = 1000
COMMAND = Path(str(files("qoqpit.remote").joinpath("note_command.py")))
PLAN = (
    "<h1>Plan</h1><p>Read the login code.</p><p>Fix the redirect.</p>"
    "<svg viewBox='0 0 40 20' width='160'><rect id='box' x='1' y='1' width='18' height='18'/>"
    "<circle cx='30' cy='10' r='8'/></svg>"
)
PLAN_2 = (
    "<h1>Plan</h1><p>Read the login code.</p><p>Fix the redirect after sign-in.</p>"
    "<p>Write a test.</p><svg viewBox='0 0 40 20' width='160'><rect id='box' x='1' y='1' "
    "width='18' height='18'/></svg>"
)


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def kernel(tmp_path: Path, local: FakePlace) -> Iterator[Served]:
    async def prepare(kernel: Kernel) -> None:
        for name in ("Planner", "Reviewer", "Observer"):
            await create(kernel, place="local", name=name)

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def session(kernel: Served, name: str) -> str:
    sessions = kernel.call("kernel.sessions.list")["sessions"]
    found: str = next(each["id"] for each in sessions if each["name"] == name)
    return found


def agent(local: FakePlace, kernel: Served, name: str, folder: Path) -> Path:
    """The folder the kernel installed the session's commands in, as its agent sees it."""
    prefix = f"{local.LAUNCHES}/{message_launch(session(kernel, name))}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / IDENTITY).write_text(local.files[f"{prefix}/{IDENTITY}"].data.decode())
    return folder


def note(folder: Path, *arguments: str, stdin: str = "") -> Any:
    """The installed note command, run as a program from the agent's shell."""
    done = subprocess.run(
        [str(COMMAND), *arguments],
        input=stdin,
        env=shell(**{FOLDER_VARIABLE: str(folder)}),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def choose(page: Page, name: str) -> None:
    page.locator(".row", has_text=name).locator(".row-main").click()


def shown(page: Page) -> FrameLocator:
    return page.frame_locator("#note iframe")


def view(page: Page, name: str) -> None:
    """Press the head's button of the view `name`, "Note" for the chat and the note."""
    label = "Chat and note" if name == "Note" else name
    page.locator("#views").get_by_role("button", name=label, exact=True).click()


def more(page: Page, item: str) -> None:
    """Choose `item` from the More menu of the note's bar."""
    page.locator("#note").get_by_role("button", name="More for this note").click()
    page.get_by_role("menu", name="More for this note").get_by_role("menuitem", name=item).click()


def open_plan(page: Page, kernel: Served) -> str:
    planner = session(kernel, "Planner")
    created = kernel.call(
        "kernel.notes.create", {"title": "Login plan", "content": PLAN, "session": planner}
    )
    choose(page, "Planner")
    page.get_by_role("navigation", name="Notes").get_by_role("button", name="Login plan").click()
    expect(shown(page).locator("h1")).to_have_text("Plan")
    return str(created["id"])


def test_a_note_an_agent_creates_is_shown_beside_its_chat_within_a_second(
    opened: Opened, kernel: Served, local: FakePlace, tmp_path: Path
) -> None:
    page = opened.page
    choose(page, "Planner")
    expect(page.locator("#views").get_by_role("button")).to_have_count(2)
    planner = agent(local, kernel, "Planner", tmp_path / "planner")

    created = note(planner, "create", "Login plan", stdin=PLAN)

    expect(page.locator("#notes .note-tab")).to_have_text("Login plan", timeout=SECOND)
    expect(page.locator("#note")).to_be_visible(timeout=SECOND)
    expect(page.locator("#chat")).to_be_visible()
    expect(page.locator("#title")).to_have_text("Planner")
    expect(page.locator(".note-title")).to_have_text("Login plan")
    expect(page.locator(".note-about")).to_have_text(re.compile("^Changed by.*Planner · just now$"))
    expect(page.locator(".note-about")).to_have_attribute(
        "title", re.compile(r"^Version 1 · written by Planner · ")
    )
    bar = page.locator("#note .note-toolbar")
    assert bar.evaluate("(bar) => bar.getBoundingClientRect().height") == 44
    tools = bar.get_by_role("button")
    names = tools.evaluate_all("(buttons) => buttons.map((button) => button.ariaLabel)")
    assert names == [
        None,
        "Attach to a session",
        "Edit",
        "History",
        "Save as PDF",
        "More for this note",
        "Close the note",
    ]
    expect(page.locator("#note .note-holders .holder")).to_have_attribute("aria-label", "Planner")
    expect(page.locator(".note-banner")).to_be_hidden()
    expect(shown(page).locator("h1")).to_have_text("Plan", timeout=SECOND)
    expect(shown(page).locator("svg circle")).to_be_visible()
    assert created["id"] == "login-plan"
    assert note(planner, "list") == [
        {k: v for k, v in created.items() if k != "content"},
    ]
    pressed = page.locator("#views [aria-pressed=true]")
    expect(pressed).to_have_attribute("aria-label", "Chat and note")
    expect(page.locator(".note-new")).to_have_count(0)

    choose(page, "Reviewer")
    expect(page.locator("#notes .note-tab")).to_have_count(0)
    expect(page.get_by_role("button", name="Attach a note")).to_be_visible()
    expect(page.locator("#note")).to_be_hidden()
    expect(page.locator("#title")).to_have_text("Reviewer")


def test_a_rewrite_is_marked_until_the_person_has_had_the_note_open(
    opened: Opened, kernel: Served, local: FakePlace, tmp_path: Path
) -> None:
    page = opened.page
    choose(page, "Planner")
    planner = agent(local, kernel, "Planner", tmp_path / "planner")
    first = note(planner, "create", "Login plan", stdin=PLAN)
    expect(shown(page).locator("h1")).to_have_text("Plan")
    view(page, "Chat")
    expect(page.locator("#note")).to_be_hidden()

    note(planner, "write", first["id"], "--base", "1", stdin=PLAN_2)

    tab = page.locator("#notes .note-tab")
    expect(tab.locator(".note-new")).to_be_visible(timeout=SECOND)
    tab.click()
    frame = shown(page)
    expect(frame.locator("ins.q-ins")).to_have_text(["redirect after sign-in."], timeout=SECOND)
    expect(frame.locator("del.q-del")).to_have_text(["redirect. "])
    expect(frame.locator("p.q-added")).to_have_text("Write a test.")
    expect(frame.locator("p.q-changed")).to_have_count(1)
    expect(frame.locator("p:not([class])")).to_have_text(["Read the login code."])
    expect(tab.locator(".note-new")).to_have_count(0)
    expect(page.locator(".note-about")).to_have_attribute("title", re.compile("^Version 2 "))
    banner = page.locator("#note .note-banner")
    expect(banner).to_have_text(
        "Planner changed this note since you last had it open. Changes are marked.Hide marks"
    )

    third = PLAN_2.replace("Write a test.", "Write two tests.")
    note(planner, "write", first["id"], "--base", "2", stdin=third)
    expect(frame.locator("ins.q-ins")).to_have_text(["two tests."], timeout=SECOND)
    expect(frame.locator("del.q-del")).to_have_text(["a test. "])
    expect(frame.locator("p.q-added")).to_have_count(0)
    expect(banner).to_contain_text("Planner changed this note while you read it.")
    banner.get_by_role("button", name="Hide marks").click()
    expect(banner).to_be_hidden()
    expect(frame.locator(".q-changed, .q-added, ins, del")).to_have_count(0)
    expect(page.locator("#note").get_by_role("button", name="Edit", exact=True)).to_be_focused()

    view(page, "Chat")
    expect(page.locator("#note")).to_be_hidden()
    view(page, "Note")
    expect(shown(page).locator("p", has_text="Write two tests.")).to_be_visible()
    expect(shown(page).locator(".q-changed, .q-added, ins, del")).to_have_count(0)

    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    expect(shown(page).locator("h1")).to_have_text("Plan")
    expect(shown(page).locator("p", has_text="Write two tests.")).to_be_visible()
    expect(shown(page).locator(".q-changed, .q-added, ins, del")).to_have_count(0)
    expect(page.locator(".note-new")).to_have_count(0)


def test_renaming_in_place_updates_the_tab_and_heading_in_two_pages(
    opened: Opened,
    kernel: Served,
    local: FakePlace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = datetime(2026, 12, 6, 10, tzinfo=UTC)
    monkeypatch.setattr(note_store, "now", lambda: clock)
    page = opened.page
    choose(page, "Planner")
    planner = agent(local, kernel, "Planner", tmp_path / "planner")
    first = note(planner, "create", "Login plan", stdin=PLAN)
    clock = clock.replace(hour=11)
    note(planner, "write", first["id"], "--base", "1", stdin=PLAN_2)
    expect(page.get_by_role("heading", name="Login plan")).to_be_visible()
    other = opened.context.new_page()
    other.goto(kernel.address)
    expect(other.get_by_role("heading", name="Login plan")).to_be_visible()

    clock = clock.replace(hour=12)
    more(page, "Rename")
    title = page.get_by_role("textbox", name="Note title")
    expect(title).to_be_focused()
    title.fill("Sign-in plan")
    title.press("Enter")

    for window in (page, other):
        expect(window.locator("#notes .note-tab")).to_have_text("Sign-in plan")
        expect(window.get_by_role("heading", name="Sign-in plan")).to_be_visible()
        written_at = window.evaluate("() => new Date('2026-12-06T11:00:00Z').toLocaleString()")
        expect(window.locator(".note-about")).to_have_attribute(
            "title", f"Version 2 · written by Planner · {written_at}", timeout=SECOND
        )
    expect(page.get_by_role("button", name="More for this note")).to_be_focused()
    expect(page.locator(".note-frame")).to_have_attribute("title", "Sign-in plan")
    expect(shown(page).locator("h1")).to_have_text("Plan")


def test_refused_titles_keep_the_old_heading_and_explain_why(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    open_plan(page, kernel)
    more_button = page.get_by_role("button", name="More for this note")
    title = page.get_by_role("textbox", name="Note title")
    more(page, "Rename")
    expect(title).to_have_attribute("maxlength", "200")
    title.fill("  ")
    title.press("Enter")
    expect(
        page.get_by_role("alert", name="").filter(has_text="Enter a note title.")
    ).to_be_visible()
    expect(page.get_by_role("heading", name="Login plan")).to_be_visible()
    expect(page.locator("#notes .note-tab")).to_have_text("Login plan")
    expect(more_button).to_be_focused()

    more(page, "Rename")
    title.fill("Unsubmitted title")
    page.keyboard.press("Escape")
    expect(title).to_have_count(0)
    expect(more_button).to_be_focused()
    expect(page.get_by_role("heading", name="Login plan")).to_be_visible()


def test_a_note_attached_to_a_second_session_is_listed_for_both_until_detached(
    opened: Opened, kernel: Served, local: FakePlace, tmp_path: Path
) -> None:
    page = opened.page
    reviewer = session(kernel, "Reviewer")
    created = note(agent(local, kernel, "Planner", tmp_path / "p"), "create", "Plan", stdin=PLAN)
    choose(page, "Reviewer")
    expect(page.locator("#notes .note-tab")).to_have_count(0)

    kernel.call("kernel.notes.attach", {"id": created["id"], "session": reviewer})
    expect(page.locator("#notes .note-tab")).to_have_text("Plan")
    page.locator("#notes .note-tab").click()
    expect(shown(page).locator("h1")).to_have_text("Plan")
    expect(page.locator("#title")).to_have_text("Reviewer")
    choose(page, "Planner")
    expect(page.locator("#title")).to_have_text("Planner")
    expect(page.locator("#notes .note-tab")).to_have_text("Plan")
    page.locator("#notes .note-tab").click()
    expect(shown(page).locator("h1")).to_have_text("Plan")

    more(page, "Detach from this session")
    expect(page.locator("#notes .note-tab")).to_have_count(0)
    expect(page.locator("#note")).to_be_hidden()
    expect(page.locator("#chat")).to_be_visible()
    expect(page.get_by_role("button", name="Attach a note")).to_be_focused()
    choose(page, "Reviewer")
    expect(page.locator("#notes .note-tab")).to_have_text("Plan")
    holders = kernel.call("kernel.notes.list", {"session": reviewer})["notes"][0]["holders"]
    assert holders == [reviewer]


def test_attach_from_an_empty_notes_bar_offers_holder_names_and_an_unheld_note(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    shared = open_plan(page, kernel)
    reviewer = session(kernel, "Reviewer")
    kernel.call("kernel.notes.attach", {"id": shared, "session": reviewer})
    draft = kernel.call(
        "kernel.notes.create", {"title": "Detached draft", "content": "<p>Synthetic draft.</p>"}
    )
    choose(page, "Observer")
    expect(page.locator("#notes .note-tab")).to_have_count(0)
    attach = page.get_by_role("button", name="Attach a note")
    attach.press("Enter")
    dialog = page.get_by_role("dialog", name="Attach a note")
    picker = dialog.get_by_role("combobox", name="Note")
    expect(picker).to_be_focused()
    expect(picker.get_by_role("option")).to_have_text(
        ["Detached draft — No session holds this note", "Login plan — Planner, Reviewer"]
    )
    page.keyboard.press("Escape")
    expect(attach).to_be_focused()
    expect(page.locator("#notes .note-tab")).to_have_count(0)

    attach.press("Enter")
    expect(picker).to_have_value(draft["id"])
    page.keyboard.press("Tab")
    expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
    page.keyboard.press("Tab")
    expect(dialog.get_by_role("button", name="Attach", exact=True)).to_be_focused()
    page.keyboard.press("Space")
    expect(page.locator("#notes .note-tab")).to_have_text("Detached draft")
    expect(page.get_by_role("heading", name="Detached draft")).to_be_visible()
    expect(page.locator("#chat")).to_be_visible()
    expect(shown(page).get_by_text("Synthetic draft.")).to_be_visible()
    assert kernel.call("kernel.notes.get", {"id": draft["id"]})["holders"] == [
        session(kernel, "Observer"),
    ]

    attach.press("Enter")
    expect(picker.get_by_role("option")).to_have_text(["Login plan — Planner, Reviewer"])


def test_changing_session_closes_attach_dialog_and_leaves_the_note_unheld(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    created = kernel.call("kernel.notes.create", {"title": "Draft", "content": "<p>Draft</p>"})
    choose(page, "Planner")
    page.get_by_role("button", name="Attach a note").press("Enter")
    dialog = page.get_by_role("dialog", name="Attach a note")
    expect(dialog).to_be_visible()
    # A session selection from elsewhere on the page can arrive while a modal is open.
    opened.row("Reviewer").locator(".row-main").evaluate("(row) => row.click()")
    expect(dialog).to_be_hidden()
    expect(page.locator("#title")).to_have_text("Reviewer")
    expect(page.locator("#notes .note-tab")).to_have_count(0)
    assert kernel.call("kernel.notes.get", {"id": created["id"]})["holders"] == []


def test_shared_note_requires_named_confirmation_before_disappearing_from_every_bar(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    note_id = open_plan(page, kernel)
    reviewer = session(kernel, "Reviewer")
    kernel.call("kernel.notes.attach", {"id": note_id, "session": reviewer})
    other = opened.context.new_page()
    other.goto(kernel.address)
    choose(other, "Reviewer")
    other.locator("#notes .note-tab").click()
    expect(shown(other).locator("h1")).to_have_text("Plan")

    more_button = page.get_by_role("button", name="More for this note")
    more(page, "Delete…")
    dialog = page.get_by_role("dialog", name="Delete “Login plan”?")
    expect(dialog).to_be_visible()
    expect(dialog).to_have_accessible_description(
        "1 other session holds this note. Deleting removes it for every session, "
        "including all kept versions. It cannot be undone."
    )
    expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
    page.keyboard.press("Escape")
    expect(more_button).to_be_focused()
    for window in (page, other):
        expect(window.locator("#notes .note-tab")).to_have_text("Login plan")
    assert kernel.call("kernel.notes.get", {"id": note_id})["id"] == note_id

    more(page, "Delete…")
    page.keyboard.press("Tab")
    expect(dialog.get_by_role("button", name="Delete note")).to_be_focused()
    page.keyboard.press("Enter")
    expect(dialog).to_be_hidden()
    for window in (page, other):
        expect(window.locator("#notes .note-tab")).to_have_count(0)
        expect(window.locator("#note")).to_be_hidden()
    expect(page.get_by_role("button", name="Attach a note")).to_be_focused()
    assert kernel.call("kernel.notes.list")["notes"] == []


def slipped_through(kernel: Served, holder: str, content: str) -> None:
    """A note whose content the kernel's check would refuse, put straight into its store, so
    that the frame alone stands between it and the page."""

    async def work() -> None:
        assert kernel.kernel is not None
        notes = kernel.kernel.notes
        at = now()
        sly = Note(
            id="sly",
            title="Sly",
            content=content,
            holders=[holder],
            writer=None,
            version=1,
            created=at,
            updated=at,
        )
        notes.notes[sly.id] = sly
        notes.publish(NOTES_CHANGED, NoteChanged(note=info(sly), change="created"))

    kernel.run(work)


def test_a_note_runs_no_script_loads_nothing_and_follows_the_theme(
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
    slipped_through(
        kernel,
        session(kernel, "Planner"),
        "<h1>Sly</h1><script>parent.document.body.dataset.pwned = 'script'</script>"
        "<img src='https://example.com/x.png' onerror=\"parent.document.body.dataset.pwned='img'\">"
        "<p style=\"background:url('https://example.com/b.png')\">Text</p>"
        "<a href='https://example.com/'>Out</a>",
    )
    page.locator("#notes .note-tab").click()
    frame = shown(page)
    expect(frame.locator("h1")).to_have_text("Sly")
    expect(page.locator("#note iframe")).to_have_attribute(
        "sandbox", "allow-same-origin allow-popups allow-popups-to-escape-sandbox"
    )
    expect(frame.locator("a")).to_have_attribute("target", "_blank")
    expect(frame.locator("html")).to_have_attribute("data-theme", "dark")
    expect(frame.locator("html")).to_have_css("background-color", "rgb(30, 30, 30)")
    page.wait_for_timeout(300)
    assert page.locator("body").get_attribute("data-pwned") is None
    assert reached == []
    blocked = [line for line in opened.console if "violates the following Content Security" in line]
    assert {line.split("'")[1] for line in blocked} == {
        "https://example.com/x.png",
        "https://example.com/b.png",
    }

    page.evaluate("() => document.documentElement.setAttribute('data-theme', 'light')")
    page.evaluate("() => document.dispatchEvent(new Event('qoqpit:appearance'))")
    expect(frame.locator("html")).to_have_attribute("data-theme", "light")
    expect(frame.locator("html")).to_have_css("background-color", "rgb(255, 255, 255)")
    assert reached == []
    opened.close()

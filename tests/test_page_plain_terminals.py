"""A plain terminal on the page: offered in the New session form beside the harnesses, listed
among the sessions with its own mark and place, shown as its terminal alone, and opened
beside a session from the menu of the session's head, into a tab of its terminal view; a
session beside it opens in its chat until another view is chosen for it."""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.head import expect_view, head_item, head_menu, view_button
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served, unfold_advanced
from tests.page_modules import modules, run
from tests.sessions import IN_A_TERMINAL

MOMENT = "2026-12-01T10:00:00Z"
SESSION = {
    "id": "agent",
    "name": "Draft the notes",
    "harness": "fake",
    "place": "fake",
    "folder": "/work/tree",
    "created": MOMENT,
    "active": MOMENT,
}
BESIDE = "Open a terminal in this session's folder"
SHELL = {"id": "terminal-kept", "name": "Logs", "place": "fake", "folder": "/var/log"}


def plant(data: Path) -> None:
    data.mkdir()
    (data / "sessions.json").write_text(json.dumps({"sessions": [SESSION]}))
    kept = SHELL | {"created": MOMENT.replace("10:", "11:")}
    (data / "plain-terminals.json").write_text(json.dumps({"terminals": [kept]}))


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    data = tmp_path / "data"
    plant(data)
    with served(data, free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture(params=["light", "dark"])
def opened(request: pytest.FixtureRequest, browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme=request.param), kernel.address)
    yield opened
    opened.close()


def test_the_form_offers_a_plain_terminal_with_only_place_folder_and_name(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    plain = dialog.get_by_role("radio", name="Plain terminal")
    expect(dialog.get_by_role("radio").last).to_have_accessible_name(re.compile("^Plain terminal"))
    choose_agent(dialog, "fake")
    expect(unfold_advanced(dialog).get_by_label("Model")).to_be_visible()

    plain.check()
    for hidden in ("Kind of agent", "First message", "Model", "Work in", "Run in PRoot"):
        expect(dialog.get_by_label(hidden)).to_be_hidden()
    expect(dialog.get_by_label("Place")).to_be_visible()
    expect(dialog.locator(".advanced-summary")).to_have_text("Fake place")
    expect(
        dialog.get_by_text("Opens the place's shell in this folder, with no agent.")
    ).to_be_visible()
    expect(dialog.get_by_text(re.compile("^Starts as"))).to_be_hidden()
    dialog.get_by_role("textbox", name="Folder").fill("/srv/app")
    dialog.get_by_role("textbox", name="Name").fill("Build shell")
    dialog.get_by_role("button", name="Start session", exact=True).click()

    expect(dialog).to_be_hidden()
    expect(page.locator("#title")).to_have_text("Build shell")
    expect(opened.row("Build shell")).to_have_attribute("aria-current", "true")
    started = kernel.call("kernel.plainTerminals.list")["terminals"][-1]
    assert (started["name"], started["place"], started["folder"]) == (
        "Build shell",
        "fake",
        "/srv/app",
    )

    page.click("#new-session")
    plain.check()
    choose_agent(dialog, "fake")
    expect(unfold_advanced(dialog).get_by_label("Model")).to_be_visible()
    expect(
        dialog.get_by_text("Opens the place's shell in this folder, with no agent.")
    ).to_be_hidden()


def test_it_is_listed_with_its_mark_and_place_and_opens_as_its_terminal_alone(
    opened: Opened,
) -> None:
    page = opened.page
    row = opened.row("Logs")
    mark = row.locator(".session-mark")
    expect(mark).to_have_attribute("data-icon", "terminal")
    expect(mark.locator(".harness-mark")).to_have_count(0)
    expect(row.locator(".row-facts .place")).to_have_text("Fake place")
    expect(row.locator(".row-facts .state")).to_have_count(0)
    expect(row.locator(".row-main")).to_have_attribute("title", "Shell in /var/log (Ctrl+2)")
    expect(row.locator(".row-main")).to_have_accessible_name(
        re.compile("^Logs.*Plain terminal, no agent.*Fake place")
    )

    row.locator(".row-main").click()
    expect(page.locator("#title")).to_have_text("Logs")
    expect(page.locator("#session-mark .session-mark")).to_have_attribute("data-icon", "terminal")
    expect(page.locator("#terminal")).to_be_visible()
    expect(page.locator("#chat")).to_be_hidden()
    expect(page.locator("#views")).to_be_hidden()
    expect(page.locator("#session-dot")).to_be_hidden()
    expect(page.locator("#notes")).to_be_hidden()
    menu = head_menu(page)
    expect(menu.get_by_role("menuitem", name=BESIDE)).to_have_count(0)
    expect(menu.get_by_role("menuitem", name="New note…")).to_have_count(0)
    page.keyboard.press("Escape")

    page.reload()
    expect(page.locator("#title")).to_have_text("Logs")
    expect(page.locator("#terminal")).to_be_visible()


def test_its_row_has_a_place_number_and_the_key_opens_it(opened: Opened) -> None:
    page = opened.page
    opened.row("Draft the notes").locator(".row-main").click()
    numbers = page.locator(".row .place-key")
    page.keyboard.down("Control")
    expect(numbers).to_have_text(["1", "2"])
    expect(opened.row("Logs").locator(".place-key")).to_have_text("2")
    page.keyboard.press("Digit2")
    page.keyboard.up("Control")
    expect(page.locator("#title")).to_have_text("Logs")
    expect(page.locator("#terminal")).to_be_visible()
    expect(page.locator("#chat")).to_be_hidden()
    expect(opened.row("Logs").locator(".row-main")).to_have_attribute(
        "aria-keyshortcuts", "Control+2"
    )


def test_it_is_renamed_and_ended_from_its_row(opened: Opened, kernel: Served) -> None:
    page = opened.page
    row = opened.row("Logs")
    row.hover()
    row.get_by_role("button", name="Rename Logs").click()
    field = page.get_by_role("textbox", name="New name for Logs")
    field.fill("Server logs")
    field.press("Enter")
    expect(opened.row("Server logs")).to_be_visible()

    row = opened.row("Server logs")
    row.hover()
    row.get_by_role("button", name="End Server logs").click()
    dialog = page.get_by_role("dialog", name="End “Server logs”?")
    expect(dialog).to_contain_text("Its shell and whatever runs in it stop")
    dialog.get_by_role("button", name="End terminal").click()
    expect(opened.row("Server logs")).to_have_count(0)
    assert kernel.call("kernel.plainTerminals.list")["terminals"] == []

    row = opened.row("Draft the notes")
    row.hover()
    row.get_by_role("button", name="End Draft the notes").click()
    expect(page.get_by_role("button", name="End session")).to_be_visible()


def test_a_sessions_head_opens_a_plain_terminal_in_its_place_and_folder(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    opened.row("Draft the notes").locator(".row-main").click()
    head_item(page, BESIDE)

    expect(page.locator("#title")).to_have_text("Draft the notes")
    expect(page.locator("#terminal")).to_be_visible()
    tabs = page.locator("#terminal .terminal-tabs [role='tab']")
    expect(tabs).to_have_text(["Terminal 1"])
    expect(tabs.locator("svg")).to_have_count(1)
    expect_view(page, "Chat and terminal")
    beside = kernel.call("kernel.plainTerminals.list")["terminals"][-1]
    assert (beside["place"], beside["folder"], beside["beside"]) == ("fake", "/work/tree", "agent")
    expect(opened.row("Terminal 1").locator(".session-mark")).to_have_attribute(
        "data-icon", "terminal"
    )


def test_a_note_by_itself_offers_no_terminal_and_its_session_offers_one_again(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    note = kernel.call("kernel.notes.create", {"title": "Loose idea", "content": "<p>Idea</p>"})
    kernel.call("kernel.notes.attach", {"id": note["id"], "session": "agent"})
    page.set_viewport_size({"width": 640, "height": 480})
    opened.row("Draft the notes").locator(".row-main").click()
    expect(head_menu(page).get_by_role("menuitem", name=BESIDE)).to_be_visible()
    page.keyboard.press("Escape")

    page.locator("#open-notes").click()
    page.locator(".note-row", has_text="Loose idea").locator(".note-row-main").click()
    expect(page.locator("#title")).to_have_text("Loose idea")
    expect(page.locator("#session-menu")).to_be_hidden()
    one_row = page.evaluate("document.querySelector('.bar').getBoundingClientRect().height < 60")

    head = page.locator(".note-page-head")
    head.get_by_role("button", name="Open beside Draft the notes").click()
    expect(page.locator("#title")).to_have_text("Draft the notes")
    head_item(page, BESIDE)
    expect(page.locator("#terminal")).to_be_visible()
    expect(page.locator("#title")).to_have_text("Draft the notes")
    beside = kernel.call("kernel.plainTerminals.list")["terminals"][-1]
    assert (beside["folder"], beside["beside"]) == ("/work/tree", "agent")
    assert one_row


LONG_NAME = "Find out why the nightly import of the partner catalogue stops halfway through"
HEAD = """() => {
    const box = (s) => document.querySelector(s).getBoundingClientRect();
    const parts = ['#title', '#notes', '#views', '#open-files', '#session-menu'].map(box);
    const [title, ...tail] = parts;
    const apart = (a, b) =>
        a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
    const bar = box('.bar');
    return {
        height: bar.height,
        inside: parts.every((b) => b.left >= bar.left && b.right <= bar.right),
        apart: parts.every((a, i) => parts.slice(i + 1).every((b) => apart(a, b))),
        oneRow: tail.every((b) => b.top < title.bottom && b.bottom > title.top),
        model: document.querySelector('.bar').textContent.includes('Sonnet'),
    };
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_at_a_narrow_width_the_head_keeps_one_row_and_its_menu_offers_a_terminal(
    browser: Browser, tmp_path: Path, scheme: Literal["light", "dark"]
) -> None:
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    with served(tmp_path / "data", free_port(), harness) as kernel:
        params = {"harness": "fake", "place": "fake", "folder": "/w", "name": LONG_NAME}
        created = kernel.call("kernel.sessions.create", params)
        note = {"title": "Plan", "content": "<p>Plan</p>", "session": created["id"]}
        kernel.call("kernel.notes.create", note)
        usage = Usage("r1", "claude-sonnet-5-5", effort="medium")

        async def reply() -> None:
            harness.session(created["id"]).play(Takes("Go on"), Says("Done.", usage), Finishes())

        kernel.run(reply)
        context = browser.new_context(viewport={"width": 1280, "height": 600}, color_scheme=scheme)
        opened = Opened(context, kernel.address)
        page = opened.page
        opened.row(LONG_NAME).locator(".row-main").click()
        expect(page.locator("#views")).to_be_visible()
        expect(page.locator("#notes .note-tab")).to_have_text("Plan")
        wide = page.evaluate(HEAD)

        page.set_viewport_size({"width": 640, "height": 480})
        narrow = page.evaluate(HEAD)
        head_item(page, BESIDE)
        expect(page.locator("#terminal")).to_be_visible()
        expect(page.locator("#terminal .terminal-tab", has_text="Terminal 1")).to_be_visible()
        expect(page.locator("#title")).to_have_text(LONG_NAME)
        beside = kernel.call("kernel.plainTerminals.list")["terminals"][-1]
        opened.close()

    expected = {"height": 44, "inside": True, "apart": True, "oneRow": True, "model": False}
    assert wide == expected
    assert narrow == expected
    assert (beside["folder"], beside["beside"]) == ("/w", created["id"])


def test_what_a_row_shows_and_when_a_session_offers_one_beside(browser: Browser) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const plain = await import('/plain-terminals.js');
            const names = { harnesses: new Map(), places: new Map([['p', 'Place P']]) };
            const entry = plain.entryOf({ id: 't', name: 'Shell', place: 'p', folder: '/w' });
            const places = [{ id: 'p' }, { id: 'c', worktreeOnly: true }];
            const list = new sidebar.SessionList();
            list.replace([{ id: 's', created: 'b' }]);
            list.replace([{ ...entry, created: 'a' }], true);
            list.replace([{ id: 'r', created: 'c' }]);
            return {
                shown: plain.describePlain(entry, names),
                params: [
                    { place: 'p', folder: ' /w ', name: ' ', pickedFolder: null },
                    { place: 'p', folder: 'x', name: 'N', pickedFolder: '/y' },
                ].map(plain.newPlainTerminal),
                offers: [
                    { id: 's', place: 'p', state: 'idle' },
                    { id: 's', place: 'p', state: 'ended' },
                    { id: 's', place: 'c', state: 'idle' },
                    entry,
                    null,
                ].map((session) => plain.offersBeside(session, places)),
                listed: list.ordered().map((each) => each.id),
            };
            """,
        )

    assert result["shown"] == {
        "mark": {
            "kind": "Plain terminal, no agent",
            "icon": "terminal",
            "harness": None,
            "drawing": None,
            "letters": "",
            "proot": False,
        },
        "name": "Shell",
        "place": "Place P",
        "title": "Shell in /w",
    }
    assert result["params"] == [
        {"place": "p", "folder": "/w"},
        {"place": "p", "folder": "/y", "name": "N"},
    ]
    assert result["offers"] == [True, False, False, False, False]
    assert result["listed"] == ["t", "r"]


def test_a_session_opens_in_the_chat_keeps_a_chosen_view_and_a_plain_terminal_its_terminal(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    chat, terminal = page.locator("#chat"), page.locator("#terminal")
    opened.row("Draft the notes").locator(".row-main").click()
    expect_view(page, "Chat")
    expect(chat).to_be_visible()
    expect(terminal).to_be_hidden()
    view_button(page, "Chat and note").click()
    expect_view(page, "Chat and note")

    opened.row("Logs").locator(".row-main").click()
    expect(terminal).to_be_visible()
    expect(chat).to_be_hidden()
    params = {"harness": "fake", "place": "fake", "folder": "/work", "name": "Check the build"}
    kernel.call("kernel.sessions.create", params)
    opened.row("Check the build").locator(".row-main").click()
    expect_view(page, "Chat")
    expect(terminal).to_be_hidden()

    page.reload()
    opened.row("Draft the notes").locator(".row-main").click()
    expect_view(page, "Chat and note")
    expect(chat).to_be_visible()
    expect(terminal).to_be_hidden()

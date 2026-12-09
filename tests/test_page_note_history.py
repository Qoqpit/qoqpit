"""A note's History in a browser against a kernel with the fake harness: the kept versions
listed newest first in the Versions popover of the note's bar, the current one labelled, an
earlier one shown in place of the note with what differs from the current one marked and the
way back, and a restore that makes it the person's newest version, beside the chat and on the
note's own page, in the light and the dark theme; a note of one version takes the focus into
the popover and Escape gives it back, on a computer and from More on a telephone."""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import (
    Browser,
    FrameLocator,
    Locator,
    Page,
    ViewportSize,
    WebSocketRoute,
    expect,
)

from qoqpit.kernel.core import Kernel
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, key, place
from tests.page import Opened, Served, served
from tests.page_modules import modules, run
from tests.sessions import create
from tests.test_page_notes import PLAN, PLAN_2, choose, session, view

SIZES: dict[str, ViewportSize] = {
    "computer": {"width": 1280, "height": 800},
    "telephone": {"width": 390, "height": 844},
}


def about(version: int, writer: str) -> re.Pattern[str]:
    """The tooltip of the line under the note's bar: its version and who wrote it."""
    return re.compile(f"^Version {version} · written by {writer} · ")


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def kernel(tmp_path: Path, local: FakePlace) -> Iterator[Served]:
    async def prepare(kernel: Kernel) -> None:
        await create(kernel, place="local", name="Planner")

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        planner = session(serving, "Planner")
        params = {"title": "Login plan", "content": PLAN, "session": planner}
        serving.call("kernel.notes.create", params)
        rewrite = {"id": "login-plan", "content": PLAN_2, "base": 1, "key": key(local, planner)}
        serving.call("kernel.notes.write", rewrite)
        yield serving


def rows(page: Page) -> Locator:
    return page.get_by_role("menu", name="Versions of “Login plan”").locator(".menu-row")


def earlier(page: Page, frame: FrameLocator) -> Locator:
    """Choose version 1 from History; the strip that marks it."""
    page.get_by_role("button", name="History").click()
    rows(page).nth(1).click()
    strip = page.get_by_role("region", name="Earlier version")
    expect(strip).to_contain_text("Earlier version · Version 1 · another client")
    expect(frame.locator("svg circle")).to_be_visible()
    return strip


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_history_beside_the_chat_lists_shows_an_earlier_version_and_restores_it(
    browser: Browser, kernel: Served, scheme: Literal["light", "dark"]
) -> None:
    opened = Opened(browser.new_context(color_scheme=scheme), kernel.address)
    page = opened.page
    opened.row("Planner").locator(".row-main").click()
    page.get_by_role("navigation", name="Notes").get_by_role("button", name="Login plan").click()
    frame = page.frame_locator("#note iframe")
    expect(frame.locator("p", has_text="Write a test.")).to_be_visible()

    page.get_by_role("button", name="History").click()
    menu = page.get_by_role("menu", name="Versions of “Login plan”")
    expect(menu.locator(".menu-heading")).to_have_text("Versions")
    expect(rows(page)).to_have_count(2)
    expect(rows(page).nth(0)).to_have_text(re.compile("Planner.+Current$"))
    expect(rows(page).nth(0)).to_have_attribute("aria-checked", "true")
    expect(rows(page).nth(0).locator(".session-mark")).to_have_count(1)
    expect(rows(page).nth(1)).to_have_text(re.compile("^Another client"))
    box = rows(page).nth(1).bounding_box()
    assert box is not None
    assert box["height"] >= 40
    page.keyboard.press("Escape")

    strip = earlier(page, frame)
    expect(frame.locator("ins.q-ins")).to_have_text(["redirect. "])
    expect(frame.locator("del.q-del")).to_have_text(["redirect after sign-in."])
    expect(frame.locator("p.q-removed")).to_have_text("Write a test.")
    expect(frame.locator("svg circle")).to_be_visible()
    expect(page.get_by_role("button", name="Edit")).to_be_hidden()
    expect(page.locator(".note-about")).to_have_attribute("title", about(2, "Planner"))
    strip.get_by_role("button", name="Back to the current note").click()
    expect(strip).to_be_hidden()
    expect(frame.locator("p", has_text="Write a test.")).to_be_visible()
    expect(page.get_by_role("button", name="Edit")).to_be_visible()
    strip = earlier(page, frame)
    view(page, "Chat")
    view(page, "Note")
    expect(strip).to_be_visible()
    expect(frame.locator("svg circle")).to_be_visible()
    strip.get_by_role("button", name="Restore this version").click()
    expect(strip).to_be_hidden()
    expect(page.locator(".note-about")).to_have_attribute("title", about(3, "you"))
    expect(frame.locator("svg circle")).to_be_visible()
    expect(frame.locator("p.q-removed")).to_have_text("Write a test.")
    expect(page.locator("#note .note-banner")).to_contain_text("You changed this note.")
    page.get_by_role("button", name="History").click()
    expect(rows(page)).to_have_count(3)
    expect(rows(page).nth(0)).to_have_text(re.compile("^You.+Current$"))
    assert opened.console == []
    opened.close()

    note = kernel.call("kernel.notes.get", {"id": "login-plan"})
    assert (note["version"], note["person"], note["content"]) == (3, True, PLAN)
    assert len(kernel.call("kernel.notes.versions", {"id": "login-plan"})["versions"]) == 3


def test_a_restore_after_the_note_moved_on_is_refused_and_says_why(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    held: list[tuple[WebSocketRoute, str | bytes]] = []
    holding = False

    def route(socket: WebSocketRoute) -> None:
        server = socket.connect_to_server()

        def reply(message: str | bytes) -> None:
            params = json.loads(message).get("params") or {}
            if holding and params.get("topic") == "kernel.notes.changed":
                held.append((socket, message))
            else:
                socket.send(message)

        socket.on_message(server.send)
        server.on_message(reply)

    context = browser.new_context()
    context.route_web_socket("**/api/v1/ws", route)
    opened = Opened(context, kernel.address)
    page = opened.page
    opened.row("Planner").locator(".row-main").click()
    page.get_by_role("navigation", name="Notes").get_by_role("button", name="Login plan").click()
    frame = page.frame_locator("#note iframe")
    strip = earlier(page, frame)
    holding = True
    third = {"id": "login-plan", "content": "<p>Third.</p>", "base": 2}
    kernel.call("kernel.notes.write", third | {"key": key(local, session(kernel, "Planner"))})

    strip.get_by_role("button", name="Restore this version").click()
    error = page.locator(".note-history > .error")
    expect(error).to_contain_text(
        "Not restored: the note login-plan was written again after version 2"
    )
    expect(strip).to_be_visible()
    holding = False
    for socket, message in held:
        socket.send(message)
    strip.get_by_role("button", name="Back to the current note").click()
    expect(frame.locator("ins.q-ins")).to_have_text(["Third."])
    expect(page.locator(".note-about")).to_have_attribute("title", about(3, "Planner"))
    assert opened.console == []
    opened.close()

    note = kernel.call("kernel.notes.get", {"id": "login-plan"})
    assert (note["version"], note["content"]) == (3, "<p>Third.</p>")


def test_an_earlier_version_stays_marked_against_the_version_seen_after_a_write_elsewhere(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    opened = Opened(browser.new_context(), kernel.address)
    page = opened.page
    opened.row("Planner").locator(".row-main").click()
    page.get_by_role("navigation", name="Notes").get_by_role("button", name="Login plan").click()
    frame = page.frame_locator("#note iframe")
    strip = earlier(page, frame)
    third = {"id": "login-plan", "content": "<p>Third.</p>", "base": 2}
    kernel.call("kernel.notes.write", third | {"key": key(local, session(kernel, "Planner"))})

    expect(page.locator(".note-about")).to_have_attribute("title", about(3, "Planner"))
    expect(strip).to_contain_text("Version 1")
    expect(frame.locator("svg circle")).to_be_visible()
    expect(frame.locator("p.q-removed")).to_have_text("Write a test.")
    expect(frame.locator("text=Third.")).to_have_count(0)
    strip.get_by_role("button", name="Restore this version").click()
    error = page.locator(".note-history > .error")
    expect(error).to_contain_text(
        "Not restored: the note login-plan was written again after version 2"
    )
    strip.get_by_role("button", name="Back to the current note").click()
    expect(strip).to_be_hidden()
    expect(frame.locator("ins.q-ins")).to_have_text(["Third."])
    assert opened.console == []
    opened.close()
    note = kernel.call("kernel.notes.get", {"id": "login-plan"})
    assert (note["version"], note["content"]) == (3, "<p>Third.</p>")


def test_an_earlier_version_goes_with_its_note_when_another_session_is_chosen(
    browser: Browser, kernel: Served
) -> None:
    reviewer = kernel.call(
        "kernel.sessions.create",
        {"harness": "fake", "place": "local", "folder": "/w", "name": "Reviewer"},
    )["id"]
    kernel.call(
        "kernel.notes.create",
        {"title": "Review", "content": "<h1>Review</h1><p>Own note.</p>", "session": reviewer},
    )
    opened = Opened(browser.new_context(), kernel.address)
    page = opened.page
    notes = page.get_by_role("navigation", name="Notes")
    opened.row("Reviewer").locator(".row-main").click()
    notes.get_by_role("button", name="Review").click()
    frame = page.frame_locator("#note iframe")
    expect(frame.locator("h1")).to_have_text("Review")
    opened.row("Planner").locator(".row-main").click()
    notes.get_by_role("button", name="Login plan").click()
    strip = earlier(page, frame)

    opened.row("Reviewer").locator(".row-main").click()
    expect(strip).to_be_hidden()
    expect(page.locator(".note-title")).to_have_text("Review")
    expect(frame.locator("p")).to_have_text("Own note.")
    expect(frame.locator("svg")).to_have_count(0)
    page.get_by_role("button", name="History").click()
    expect(
        page.get_by_role("menu", name="Versions of “Review”").locator(".menu-row")
    ).to_have_count(1)
    page.keyboard.press("Escape")

    opened.row("Planner").locator(".row-main").click()
    expect(strip).to_be_hidden()
    expect(page.locator(".note-title")).to_have_text("Login plan")
    expect(frame.locator("p", has_text="Write a test.")).to_be_visible()
    expect(frame.locator("svg circle")).to_have_count(0)
    assert opened.console == []
    opened.close()
    assert kernel.call("kernel.notes.get", {"id": "login-plan"})["version"] == 2


def test_history_on_the_notes_own_page_restores_an_earlier_version(
    browser: Browser, kernel: Served
) -> None:
    opened = Opened(browser.new_context(color_scheme="dark"), kernel.address)
    page = opened.page
    page.locator("#open-notes").click()
    page.locator(".note-row", has_text="Login plan").locator(".note-row-main").click()
    frame = page.frame_locator(".note-page iframe")
    expect(frame.locator("p", has_text="Write a test.")).to_be_visible()

    strip = earlier(page, frame)
    expect(page.locator(".note-page-actions")).to_be_hidden()
    strip.get_by_role("button", name="Restore this version").click()
    expect(strip).to_be_hidden()
    expect(page.locator(".note-page .note-about")).to_have_attribute("title", about(3, "you"))
    expect(page.locator(".note-page-actions")).to_be_visible()
    expect(frame.locator("svg circle")).to_be_visible()
    assert opened.console == []
    opened.close()


@pytest.mark.parametrize("size", ["computer", "telephone"])
def test_the_versions_of_a_note_of_one_version_take_the_focus_and_escape_gives_it_back(
    browser: Browser, kernel: Served, size: str
) -> None:
    planner = session(kernel, "Planner")
    kernel.call("kernel.notes.create", {"title": "Risks", "content": PLAN, "session": planner})
    context = browser.new_context(viewport=SIZES[size], color_scheme="light")
    opened = Opened(context, kernel.address)
    page = opened.page
    note = page.locator("#note")
    if size == "computer":
        choose(page, "Planner")
        page.get_by_role("navigation", name="Notes").get_by_role("button", name="Risks").click()
        opener = note.get_by_role("button", name="History")
        opener.click()
    else:
        page.get_by_role("button", name="Show the sidebar").first.click()
        choose(page, "Planner")
        page.locator("#session-menu").click()
        page.get_by_role("menuitem", name="Risks").click()
        # History is in More on a telephone, so the focus goes back to More.
        opener = note.get_by_role("button", name="More for this note")
        opener.click()
        page.get_by_role("menuitem", name="History").click()
    menu = page.get_by_role("menu", name="Versions of “Risks”")
    expect(menu.locator(".menu-text")).to_have_text("No earlier version is kept yet.")
    expect(menu.get_by_role("menuitemradio")).to_be_focused()

    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(opener).to_be_focused()
    expect(note.locator(".note-title-text")).to_have_text("Risks")
    assert opened.console == []
    opened.close()


def test_the_versions_are_newest_first_with_the_current_one_labelled(browser: Browser) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const history = await import('/note-history.js');
            const names = (id) => ({ s: 'Planner' })[id] ?? null;
            const at = '2026-12-01T10:00:00Z';
            const kept = [
                { version: 1, writer: null, person: false, written: at },
                { version: 2, writer: 's', person: false, written: at },
                { version: 3, writer: null, person: true, written: at },
            ];
            const chosen = [];
            const marks = (version) => `mark ${version.version}`;
            const choose = (v) => chosen.push(v);
            const [heading, ...rows] = history.historyRows(kept, names, choose, marks);
            rows[2].action();
            const one = history.historyRows(kept.slice(0, 1), names, () => {});
            const when = (await import('/note-toolbar.js')).agoWords(at);
            return {
                heading,
                labels: rows.map((row) => row.label),
                descriptions: rows.map((row) => row.description === when),
                marks: rows.map((row) => row.mark),
                values: rows.map((row) => row.value),
                current: rows.map((row) => row.current),
                chosen,
                one: one.map((row) => row.heading ?? row.text ?? row.label),
            };
            """,
        )

    assert result == {
        "heading": {"heading": "Versions"},
        "labels": ["You", "Planner", "Another client"],
        "descriptions": [True, True, True],
        "marks": ["mark 3", "mark 2", "mark 1"],
        "values": ["Current", None, None],
        "current": [True, False, False],
        "chosen": [1],
        "one": ["Versions", "Another client", "No earlier version is kept yet."],
    }

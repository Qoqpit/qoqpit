"""The page in a browser against a kernel with the fake harness: the sidebar, its events,
creating and ending a session, the themes, and reconnecting after a restart."""

from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES, PlaceState
from qoqpit.testing.fake_harness import FakeHarness, Takes
from qoqpit.testing.places import FakePlace
from tests.head import expect_view, view_menu
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served, unfold_advanced

SECOND = 1000


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness()


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    context = browser.new_context(color_scheme="light")
    opened = Opened(context, kernel.address)
    yield opened
    opened.close()


def test_a_session_is_created_and_ended_from_the_sidebar_over_the_api_only(
    opened: Opened, kernel: Served, tmp_path: Path
) -> None:
    page = opened.page
    empty = page.locator(".sessions .sessions-empty")
    expect(empty).to_contain_text("No sessions yet. A session is an agent working in one folder.")

    empty.get_by_role("button", name="New session").click()
    choose_agent(page.locator("#create-dialog"), "fake")
    unfold_advanced(page.locator("#create-dialog"))
    page.select_option("#create-dialog select[name=place]", "fake")
    model = page.locator("#create-dialog select[name=model]")
    expect(model).to_have_value('{"source":"own"}')
    expect(model.locator("optgroup")).to_have_attribute("label", "The harness's own login")
    expect(model.locator("option")).to_have_text(["Default model", "Fake small", "Fake large"])
    model.select_option(label="Fake large")
    page.fill("#create-dialog input[name=folder]", str(tmp_path))
    page.fill("#create-dialog input[name=name]", "Fix the login flow")
    page.click("#create-dialog button[type=submit]")

    row = page.locator(".row", has_text="Fix the login flow")
    expect(row).to_have_attribute("aria-current", "true")
    expect(row.locator(".row-facts")).to_have_text("IdleFakeFake placefake-large")
    (created,) = kernel.call("kernel.sessions.list")["sessions"]
    assert (created["source"], created["model"]) == ("own", "fake-large")
    assert created["runInProot"] is False
    expect(page.locator("#title")).to_have_text("Fix the login flow")
    expect(page.locator("#chat .chat-text")).to_have_attribute(
        "placeholder", "Message Fix the login flow"
    )
    expect_view(page, "Chat")
    expect(view_menu(page).locator(".menu-label")).to_have_text(["Chat", "Chat and note"])
    page.keyboard.press("Escape")
    expect(page.locator("#terminal")).to_be_hidden()

    row.hover()
    row.get_by_role("button", name="End Fix the login flow").click()
    expect(page.locator("#end-title")).to_have_text("End “Fix the login flow”?")
    page.click("#end-dialog button[type=submit]")
    expect(row.locator(".state")).to_have_text("Ended")
    assert kernel.call("kernel.sessions.list")["sessions"][0]["state"] == "ended"

    row.get_by_role("button", name="Remove Fix the login flow").click()
    expect(page.locator(".sessions .sessions-empty")).to_contain_text("No sessions yet")
    expect(page.locator("#title")).to_have_text("Choose a session")

    origin = kernel.address.rstrip("/")
    api = {f"{origin}/api/v1", f"ws://{origin.removeprefix('http://')}/api/v1/ws"}
    static = {f"{origin}/{name}" for name in PAGE_FILES}
    harnesses = kernel.call("kernel.harnesses.list")["harnesses"]
    static |= {f"{origin}{harness['mark']}" for harness in harnesses if harness.get("mark")}
    assert set(opened.requests) <= api | static, set(opened.requests) - api - static
    assert opened.console == []


def test_proot_is_opt_in_and_the_form_explains_when_it_cannot_start(opened: Opened) -> None:
    page = opened.page
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    unfold_advanced(dialog)
    option = dialog.get_by_role("checkbox", name="Run in PRoot")
    expect(option).not_to_be_checked()
    expect(option).to_have_accessible_description(
        "Use separate user settings for this session. With the harness's own login, sign in there."
    )
    option.check()
    choose_agent(dialog, "fake")
    dialog.get_by_role("textbox", name="Folder").fill("/work")
    dialog.get_by_role("button", name="Start session", exact=True).click()
    expect(dialog.get_by_role("alert")).to_contain_text("cannot use PRoot")
    expect(option).to_be_checked()
    dialog.get_by_role("button", name="Cancel").click()
    page.click("#new-session")
    expect(dialog.locator("[name=runInProot]")).not_to_be_checked()


PAGE_FILES = (
    "",
    "theme.js",
    "tokens.css",
    "page.css",
    "session-head.css",
    "app.js",
    "api.js",
    "sidebar.js",
    "start-fields.js",
    "session-defaults.js",
    "session-create.js",
    "model-field.js",
    "folder-picker.js",
    "session-preparation.js",
    "main-area.js",
    "head-menu.js",
    "session-approvals.js",
    "session-name.js",
    "session-resume.js",
    "session-wake.js",
    "session-wake.css",
    "session-sleep.js",
    "session-sleep.css",
    "session-peek.js",
    "session-peek.css",
    "note-notice.js",
    "note-notice.css",
    "places.js",
    "places.css",
    "places-model.js",
    "place-page.js",
    "place-new.js",
    "side-chat.js",
    "side-chat.css",
    "compose-plus.js",
    "side-chat-selection.js",
    "session-switch.js",
    "session-switch.css",
    "fork.js",
    "fork.css",
    "model-name.js",
    "session-changes.js",
    "context-ring.js",
    "chat.css",
    "chat.js",
    "compose.css",
    "compose.js",
    "answer-length.js",
    "command-list.css",
    "command-list.js",
    "model-menu.js",
    "chat-activity.js",
    "chat-elements.js",
    "chat-items.js",
    "chat-steps.js",
    "chat-model.js",
    "chat-copy.css",
    "chat-copy.js",
    "chat-images.css",
    "chat-images.js",
    "attachments.css",
    "attachments.js",
    "attachment-draft.js",
    "chat-place.js",
    "chat-selection.css",
    "chat-selection.js",
    "selection-bar.js",
    "selection-text.js",
    "note-selection.js",
    "selection-actions.js",
    "quote-draft.js",
    "quotes.css",
    "quotes.js",
    "message-history.js",
    "question-view.js",
    "question-model.js",
    "markdown.js",
    "vendor/marked.js",
    "appearance.js",
    "settings-store.js",
    "settings-window.js",
    "settings.css",
    "setting-row.js",
    "setting-list.js",
    "setting-items.js",
    "places-page.js",
    "copy-settings.js",
    "icons.js",
    "session-mark.js",
    "session-row.js",
    "plain-terminals.js",
    "icon.svg",
    "terminal.js",
    "terminal-tabs.js",
    "terminal-tabs.css",
    "terminal-files.js",
    "vendor/xterm/xterm.css",
    "vendor/xterm/xterm.js",
    "vendor/xterm/addon-fit.js",
    "vendor/xterm/addon-web-links.js",
    "terminal-mouse.js",
    "terminal-keys.js",
    "terminal-touch.js",
    "terminal-touch.css",
    "screen-keyboard.js",
    "screen-host.js",
    "screens.js",
    "plugin-list.js",
    "notes.js",
    "note-model.js",
    "note-document.js",
    "note-list.css",
    "shortcuts.css",
    "shortcuts.js",
    "shortcut-keys.js",
    "focus-mode.css",
    "focus-mode.js",
    "selection-reading.js",
    "selection-talk.js",
    "sidebar-frame.css",
    "sidebar-frame.js",
    "sidebar-status.js",
    "setup-page.css",
    "setup-page.js",
    "note-list.js",
    "note-list-model.js",
    "menu.js",
    "note-page.js",
    "note-drag.js",
    "list-drag.js",
    "list-groups.js",
    "list-groups.css",
    "list-tabs.js",
    "sidebar.css",
    "dialogs.css",
    "dialogs.js",
    "new-session-form.js",
    "toast.js",
    "session-groups.js",
    "session-groups-model.js",
    "session-properties.js",
    "note-editor.js",
    "note-edit-model.js",
    "note-new.js",
    "note-editor.css",
    "note-history.js",
    "note-history.css",
    "note-pdf.js",
    "note-bar.js",
    "note-reading.js",
    "note-toolbar.js",
    "note-toolbar.css",
    "note-theme.js",
    "picture-viewer.js",
    "picture-viewer.css",
    "files.css",
    "files.js",
    "files-search.js",
    "file-view.js",
    "file-editor.js",
    "file-edit-model.js",
    "code-colours.js",
    "code-colour-worker.js",
    "files-model.js",
    "voice.js",
    "voice-model.js",
    "voice-talk.js",
    "voice-turns.js",
    "voice-progress.js",
    "voice-talk-view.js",
    "voice-dictation.js",
    "voice-commands.js",
    "voice-view.js",
    "voice-orb.js",
    "voice-start.js",
    "voice-notes.js",
    "note-follow.js",
    "note-point.js",
    "page-moves.js",
    "voice-settings.js",
    "voice-engines.js",
    "voice-engine-settings.js",
    "voice-cloud.js",
    "voice-capture.js",
    "voice-words.js",
    "voice-plugin-engines.js",
    "voice-picks.js",
    "voice-read-new.js",
    "voice-help.js",
    "page-commands.js",
    "notices.js",
    "notice-rules.js",
    "manifest.webmanifest",
    "app-icon.svg",
    "app-icon-180.png",
    "app-icon-192.png",
    "app-icon-512.png",
)


def test_a_refused_creation_says_why_in_the_dialog(opened: Opened) -> None:
    page = opened.page
    page.click("#new-session")
    unfold_advanced(page.locator("#create-dialog"))
    place = page.locator("#create-dialog select[name=place]")
    expect(place).not_to_have_attribute("aria-busy", "true")
    place.evaluate("(select) => select.add(new Option('Gone', 'gone'))")
    place.select_option("gone")
    page.fill("#create-dialog input[name=folder]", "/work")
    page.click("#create-dialog button[type=submit]")

    dialog = page.get_by_role("dialog", name="New session")
    alert = dialog.get_by_role("alert")
    expect(alert.locator(".error-head")).to_have_text("Could not start the session.")
    expect(alert.locator(".error-text")).to_have_text("Unknown place")
    page.click("#create-dialog .cancel")
    expect(page.locator("#create-dialog")).not_to_be_visible()


def test_opening_the_session_dialog_checks_the_places_again(opened: Opened, kernel: Served) -> None:
    page = opened.page
    places = page.locator("#create-dialog select[name=place]")

    async def set_state(state: PlaceState) -> None:
        assert kernel.kernel is not None
        fake = kernel.kernel.contributions.of(PLACES)["fake"].implementation
        assert isinstance(fake, FakePlace)
        fake.reachable = state

    page.click("#new-session")
    expect(places.locator("option[value=fake]")).to_be_enabled()
    page.click("#create-dialog .cancel")
    kernel.run(lambda: set_state(PlaceState(reachable=False, reason="connection lost")))
    page.click("#new-session")
    option = places.locator("option[value=fake]")
    expect(option).to_be_disabled()
    expect(option).to_have_text("Fake place (connection lost)")
    page.click("#create-dialog .cancel")
    kernel.run(lambda: set_state(PlaceState(reachable=True)))
    page.click("#new-session")
    expect(option).to_be_enabled()
    expect(option).to_have_text("Fake place")


def test_a_session_of_another_client_appears_within_a_second_and_its_state_follows(
    opened: Opened, kernel: Served, harness: FakeHarness
) -> None:
    page = opened.page
    page.evaluate("window.notReloaded = true")
    params = {"harness": "fake", "place": "fake", "folder": "/work", "name": "From elsewhere"}
    created = kernel.call("kernel.sessions.create", params)

    row = page.locator(".row", has_text="From elsewhere")
    expect(row.locator(".dot")).to_have_attribute("data-state", "idle", timeout=SECOND)

    async def work() -> None:
        harness.session(created["id"]).play(Takes("Fix it"))

    kernel.run(work)
    expect(row.locator(".dot")).to_have_attribute("data-state", "working", timeout=SECOND)
    expect(row.locator(".state")).to_have_text("Working")
    assert page.evaluate("window.notReloaded") is True


def test_the_chosen_session_survives_a_reload(opened: Opened, kernel: Served) -> None:
    page = opened.page
    for name in ("First", "Second"):
        kernel.call(
            "kernel.sessions.create",
            {"harness": "fake", "place": "fake", "folder": "/w", "name": name},
        )
    page.locator(".row", has_text="Second").locator(".row-main").click()

    page.reload()

    expect(page.locator(".row[aria-current=true] .row-name")).to_have_text("Second")
    expect(page.locator("#title")).to_have_text("Second")


Scheme = Literal["light", "dark"]
WHITE, DARK_GREY = "rgb(255, 255, 255)", "rgb(30, 30, 30)"


@pytest.mark.parametrize(
    ("scheme", "choice", "drawn"),
    [
        ("light", None, ("light", WHITE)),
        ("dark", None, ("dark", DARK_GREY)),
        ("light", "dark", ("dark", DARK_GREY)),
        ("dark", "light", ("light", WHITE)),
    ],
)
def test_the_page_follows_the_system_theme_or_the_one_chosen(
    browser: Browser, kernel: Served, scheme: Scheme, choice: str | None, drawn: tuple[str, str]
) -> None:
    if choice is not None:
        kernel.call("kernel.settings.set", {"key": "kernel.theme", "value": choice})
    opened = Opened(browser.new_context(color_scheme=scheme), kernel.address)
    page = opened.page
    expect(page.locator("html")).to_have_attribute("data-theme", drawn[0])
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == drawn[1]
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", drawn[0])
    opened.close()


def test_after_a_restart_the_page_reconnects_and_shows_the_current_list(
    browser: Browser, tmp_path: Path
) -> None:
    data, port = tmp_path / "data", free_port()
    with served(data, port, FakeHarness()) as first:
        opened = Opened(browser.new_context(), first.address)
        page = opened.page
        params = {"harness": "fake", "place": "fake", "folder": "/work", "name": "Before"}
        id = first.call("kernel.sessions.create", params)["id"]
        expect(opened.row("Before")).to_be_visible()

    expect(page.locator("#connection")).to_be_visible()
    expect(page.locator("#connection")).to_have_text("Reconnecting to this computer…")

    async def changed_while_away(kernel: Kernel) -> None:
        await kernel.call("kernel.sessions.rename", {"id": id, "name": "Renamed while away"})
        for _ in range(20):
            await kernel.call("kernel.ping")

    with served(data, port, FakeHarness(), changed_while_away) as second:
        expect(page.locator("#connection")).to_be_hidden(timeout=5 * SECOND)
        expect(opened.row("Renamed while away")).to_be_visible()
        expect(opened.row("Before")).to_have_count(0)
        params = {"harness": "fake", "place": "fake", "folder": "/work", "name": "After"}
        second.call("kernel.sessions.create", params)
        expect(opened.row("After")).to_be_visible(timeout=SECOND)
    opened.close()

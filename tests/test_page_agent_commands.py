"""The page command of an agent on the page, through the public API as its command calls it:
a plain terminal opened beside its session and shown alone, both side by side when asked for,
another session and a view shown, a Settings page opened, the text size and the voice of the
device set as Settings sets them, the theme followed, the person's own choice of a view ending
the page's follow, and a move no page took failing with why."""

import json
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.places import FakePlace
from tests.head import expect_view, view_button
from tests.kernel import free_port
from tests.messages import answering, key, place
from tests.page import Opened, Served, served
from tests.page_modules import modules
from tests.sessions import create


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[tuple[Served, FakePlace, dict[str, str]]]:
    """A served kernel with two sessions in the local place: Release notes and Build checks."""
    local, ids = place(), {}

    async def prepare(kernel: Kernel) -> None:
        for name in ("Build checks", "Release notes"):
            created = await create(kernel, place="local", folder="/src/acme-shop", name=name)
            ids[name] = created["id"]

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        yield serving, local, ids


@pytest.fixture(params=["light", "dark"])
def opened(
    request: pytest.FixtureRequest,
    browser: Browser,
    kernel: tuple[Served, FakePlace, dict[str, str]],
) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme=request.param), kernel[0].address)
    yield opened
    opened.close()


def ask(serving: Served, local: FakePlace, agent: str, op: str, **params: str) -> Any:
    """Run the page command as the agent of the session `agent` does: its result, or its
    refusal."""
    asked = {"key": key(local, agent), "op": op, **params}
    body = {"jsonrpc": "2.0", "id": 1, "method": "kernel.pages.command", "params": asked}
    request = urllib.request.Request(
        f"http://127.0.0.1:{serving.port}/api/v1",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as reply:
        answer: dict[str, Any] = json.load(reply)
    return answer.get("result") or answer["error"]["data"]["reason"]


def known(serving: Served, session: str, follows: str | None = None) -> None:
    """Wait until the kernel knows that the page shows `session` and follows `follows`."""
    assert serving.kernel is not None
    pages = serving.kernel.pages
    deadline = time.monotonic() + 5
    while [(s.session, s.follows) for s in list(pages.shown.values())] != [(session, follows)]:
        assert time.monotonic() < deadline, list(pages.shown.values())
        time.sleep(0.02)


def choose(opened: Opened, serving: Served, ids: dict[str, str], name: str) -> None:
    """Show the session `name`, as the person does with a click on its row."""
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    known(serving, ids[name])


def test_a_terminal_opens_beside_the_session_at_its_agents_request(
    opened: Opened, kernel: tuple[Served, FakePlace, dict[str, str]]
) -> None:
    serving, local, ids = kernel
    page = opened.page
    choose(opened, serving, ids, "Release notes")

    done = ask(serving, local, ids["Release notes"], "terminal")

    assert done == {
        "said": "Opened Terminal 1 beside Release notes, in /src/acme-shop.",
        "pages": 1,
        "kept": False,
    }
    expect(page.locator("#terminal")).to_be_visible()
    expect(page.locator("#chat")).to_be_hidden()
    expect_view(page, "Terminal")
    expect(page.locator("#terminal .terminal-tabs [role='tab']")).to_have_text(["Terminal 1"])
    expect(page.locator("#title")).to_have_text("Release notes")
    beside = serving.call("kernel.plainTerminals.list")["terminals"]
    assert [(each["beside"], each["folder"]) for each in beside] == [
        (ids["Release notes"], "/src/acme-shop")
    ]

    both = ask(serving, local, ids["Release notes"], "view", value="both")

    assert both["said"] == "Release notes shows chat and terminal now."
    expect_view(page, "Chat and terminal")
    expect(page.locator("#chat")).to_be_visible()
    expect(page.locator("#terminal")).to_be_visible()


def test_with_the_person_on_another_session_no_page_takes_the_move(
    opened: Opened, kernel: tuple[Served, FakePlace, dict[str, str]]
) -> None:
    serving, local, ids = kernel
    choose(opened, serving, ids, "Release notes")
    choose(opened, serving, ids, "Build checks")

    refused = ask(serving, local, ids["Release notes"], "terminal")

    assert refused == (
        "No page accepted the move. No page shows Release notes now. Nothing was opened."
    )
    expect(opened.page.locator("#terminal")).to_be_hidden()
    assert serving.call("kernel.plainTerminals.list")["terminals"] == []


def test_a_page_the_agent_moved_follows_it_until_the_person_chooses_a_view(
    opened: Opened, kernel: tuple[Served, FakePlace, dict[str, str]]
) -> None:
    serving, local, ids = kernel
    page = opened.page
    mine = ids["Release notes"]
    choose(opened, serving, ids, "Release notes")

    moved = ask(serving, local, mine, "session", value="Build checks")
    expect(page.locator("#title")).to_have_text("Build checks")
    expect(opened.row("Build checks")).to_have_attribute("aria-current", "true")
    viewed = ask(serving, local, mine, "view", value="note", session="Build checks")
    expect_view(page, "Chat and note")
    back = ask(serving, local, mine, "view", value="chat")
    expect(page.locator("#title")).to_have_text("Release notes")
    missing = ask(serving, local, mine, "view", value="terminal")

    view_button(page, "Chat and note").click()
    known(serving, mine)
    gone = ask(serving, local, ids["Build checks"], "view", value="chat")
    ask(serving, local, mine, "session", value="Build checks")
    known(serving, ids["Build checks"], follows=mine)
    view_button(page, "Chat").click()
    known(serving, ids["Build checks"])
    after_click = ask(serving, local, mine, "view", value="chat")

    assert (moved["said"], viewed["said"], back["said"]) == (
        "Showing Build checks.",
        "Build checks shows chat and note now.",
        "Release notes shows chat now.",
    )
    assert missing == (
        "No page accepted the move: Release notes has no terminal view on this page; it has: "
        "Chat, Chat and note. Nothing changed."
    )
    assert gone == "No page accepted the move. No page shows Build checks now. Nothing changed."
    assert after_click == (
        "No page accepted the move. No page shows Release notes now. Nothing changed."
    )
    expect(page.locator("#title")).to_have_text("Build checks")


def test_settings_text_size_voice_and_theme_change_as_settings_changes_them(
    opened: Opened, kernel: tuple[Served, FakePlace, dict[str, str]]
) -> None:
    serving, local, ids = kernel
    page = opened.page
    mine = ids["Release notes"]
    choose(opened, serving, ids, "Release notes")

    voice_page = ask(serving, local, mine, "settings", value="voice")
    dialog = page.locator("#settings")
    expect(dialog).to_be_visible()
    expect(page.locator("#settings-page-title")).to_have_text("Voice")
    page.keyboard.press("Escape")
    nowhere = ask(serving, local, mine, "settings", value="Weather")
    size = ask(serving, local, mine, "text-size", value="16")
    expect(page.locator("html")).to_have_attribute("data-text-size", "16")
    automatic = ask(serving, local, mine, "voice", value="automatic")
    theme = ask(serving, local, mine, "theme", value="dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    light = ask(serving, local, mine, "theme", value="light")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")

    assert voice_page["said"] == "Opened Settings on the Voice page."
    assert nowhere.startswith("No page accepted the move: Settings has no page Weather; it has: ")
    assert size["said"] == "The text size is now 16 px on this device."
    assert automatic["said"] == "Answers are read in the automatic voice on this device."
    assert (theme["said"], light["pages"]) == ("The theme is now dark on every page.", 0)


def test_the_logic_finds_a_thing_by_its_name_and_keeps_a_voice_for_its_language(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        found = page.evaluate(
            """async () => {
                const { named, voicesWith, viewsOf } = await import('/page-commands.js');
                const pages = [{ id: 'kernel', label: 'General' }, { id: 'voice', label: 'Voice' },
                    { id: 'setup', label: 'Set-up' }, { id: 'places', label: 'Places' }];
                const views = [{ id: 'chat', available: () => true },
                    { id: 'terminal', available: (session) => session.terminal }];
                return {
                    byId: named(pages, 'VOICE')?.label,
                    byLabel: named(pages, ' general ')?.id,
                    byWords: named(pages, 'set')?.id,
                    several: named(pages, 'e'),
                    none: named(pages, 'weather'),
                    kept: voicesWith(
                        { browser: { man: { en: 'a' } } }, { id: 'Zosia', language: 'pl-PL' }),
                    automatic: voicesWith({ browser: { man: { en: 'a' } },
                        elevenlabs: { woman: { pl: 'v' } } }, null, 'elevenlabs', 'woman'),
                    views: viewsOf(views, { terminal: false }, []).map((view) => view.id),
                };
            }"""
        )
    assert found == {
        "byId": "Voice",
        "byLabel": "kernel",
        "byWords": "setup",
        "several": None,
        "none": None,
        "kept": {
            "key": "kernel.voiceBrowserPicks",
            "value": '{"browser":{"man":{"en":"a","pl":"Zosia"}}}',
        },
        "automatic": {"key": "kernel.voicePicks", "value": '{"elevenlabs":{"woman":{}}}'},
        "views": ["chat"],
    }

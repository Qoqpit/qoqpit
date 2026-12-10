"""The New session form's Effort and Permission mode beside its Model under Advanced, and
Settings → Default sessions, one page per harness: each offers only what the harness and the
chosen model take, opens with the harness's defaults, Codex in Full access, Claude Code's
and Codex's auto-compact sizes the Ona cockpit's, names a mode in which the agent acts without
asking, and Advanced's summary says what the session will start with."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, WebSocketRoute, expect

from qoqpit.testing.fake_harness import STARTING, FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served, unfold_advanced
from tests.page_modules import modules, run


@pytest.fixture
def kernel() -> Iterator[Served]:
    with served(None, free_port(), FakeHarness(capabilities=STARTING)) as serving:
        yield serving


def fake_models_only(socket: WebSocketRoute, asked: list[dict[str, Any]] | None = None) -> None:
    """Answer a reading of the built-in harnesses' models without the kernel, so that no
    real program or login of the computer is asked; with `asked`, keep there each start of
    a built-in harness's session and refuse it."""
    server = socket.connect_to_server()

    def request(message: str | bytes) -> None:
        call = json.loads(message)
        method, params = call.get("method"), call.get("params") or {}
        if method == "kernel.modelSources.list" and params["harness"] != "fake":
            error = {"code": -32004, "message": "Not read in this test"}
            socket.send(json.dumps({"jsonrpc": "2.0", "id": call["id"], "error": error}))
        elif method == "kernel.sessions.create" and asked is not None:
            asked.append(params)
            error = {"code": -32004, "message": "Not started in this test"}
            socket.send(json.dumps({"jsonrpc": "2.0", "id": call["id"], "error": error}))
        else:
            server.send(message)

    socket.on_message(request)
    server.on_message(socket.send)


@pytest.fixture
def page(browser: Browser, kernel: Served) -> Iterator[Page]:
    context = browser.new_context(color_scheme="light")
    context.route_web_socket("**/api/v1/ws", fake_models_only)
    opened = Opened(context, kernel.address)
    yield opened.page
    opened.close()


def opened_form(page: Page) -> Locator:
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    choose_agent(dialog, "fake")
    unfold_advanced(dialog).get_by_label("Place").select_option("fake")
    return dialog


def harness_page(page: Page, name: str) -> Locator:
    """Show the Default sessions page of the harness `name` and give its card back."""
    if not page.locator("#settings").is_visible():
        page.click("#open-settings")
    page.locator(".set-item", has_text=name).click()
    expect(page.locator("#settings-page-title")).to_have_text(name)
    return page.get_by_role("region", name=name)


def test_the_form_offers_what_the_harness_and_model_take_and_starts_the_session_with_it(
    page: Page, kernel: Served
) -> None:
    dialog = opened_form(page)
    effort, mode = dialog.get_by_label("Effort"), dialog.get_by_label("Permission mode")
    line = dialog.locator(".advanced-summary")

    expect(effort.locator("option")).to_have_text(["Default", "Low", "Medium", "High"])
    expect(effort).to_have_value("")
    expect(mode.locator("option")).to_have_text(["Default", "Ask", "Auto"])
    expect(dialog.get_by_label("Auto-compact").locator("option")).to_have_text(
        ["Default", "Auto", "200k"]
    )
    expect(line).to_have_text("Default model · Fake place")
    dialog.get_by_label("Model").select_option(label="Fake small")
    expect(effort.locator("option")).to_have_text(["Default", "Low", "High"])
    effort.select_option("high")
    mode.select_option("auto")
    expect(dialog.locator("#mode-note")).to_have_text("Acts without asking.")
    expect(dialog.locator("#mode-note")).to_have_class("note-text mode-note attention")
    expect(mode).to_have_accessible_description("Acts without asking.")
    expect(line).to_have_text("Fake small · High effort · Auto · Fake place")
    dialog.get_by_role("textbox", name="Folder").fill("/work")
    dialog.get_by_role("button", name="Start").click()
    expect(dialog).to_be_hidden()

    session = kernel.call("kernel.sessions.list")["sessions"][0]
    assert (session["model"], session["effort"], session["permissionMode"]) == (
        "fake-small",
        "high",
        "auto",
    )
    assert "compact" not in session


def test_the_form_opens_with_the_harness_s_defaults_and_default_leaves_the_harness_s_own(
    page: Page, kernel: Served
) -> None:
    kernel.call(
        "kernel.sessionDefaults.set",
        {"harness": "fake", "model": "fake-large", "effort": "medium", "permissionMode": "ask"},
    )
    dialog = opened_form(page)

    expect(dialog.get_by_label("Model")).to_have_value('{"source":"own","model":"fake-large"}')
    expect(dialog.get_by_label("Effort")).to_have_value("medium")
    expect(dialog.get_by_label("Permission mode")).to_have_value("ask")
    expect(dialog.locator("#mode-note")).to_have_text("Asks before each change.")
    dialog.get_by_label("Effort").select_option("")
    dialog.get_by_role("textbox", name="Folder").fill("/work")
    dialog.get_by_role("button", name="Start").click()
    expect(dialog).to_be_hidden()

    session = kernel.call("kernel.sessions.list")["sessions"][0]
    assert (session["model"], session["effort"], session["permissionMode"]) == (
        "fake-large",
        None,
        "ask",
    )


def test_settings_keep_each_harness_s_defaults(page: Page, kernel: Served) -> None:
    card = harness_page(page, "Fake")
    effort = card.get_by_label("Effort")

    expect(effort.locator("option")).to_have_text(["Default", "Low", "Medium", "High"])
    card.get_by_label("Model", exact=True).select_option("fake-small")
    expect(effort.locator("option")).to_have_text(["Default", "Low", "High"])
    effort.select_option("low")
    card.get_by_label("Permission mode").select_option("auto")
    expect(card.locator(".mode-note")).to_have_text("Acts without asking.")
    expect(page.locator("#settings-saved")).to_have_class("set-saved on")

    listed = kernel.call("kernel.sessionDefaults.list")["harnesses"]
    (kept,) = (entry for entry in listed if entry["harness"] == "fake")
    assert (kept["model"], kept["effort"], kept["permissionMode"]) == ("fake-small", "low", "auto")


def test_claude_code_and_codex_start_at_the_ona_cockpit_s_auto_compact_sizes(
    page: Page,
) -> None:
    for name, size in (("Claude Code", "400k"), ("Codex", "350k")):
        compact = harness_page(page, name).get_by_label("Auto-compact")
        expect(compact).to_have_value(size)
        expect(compact.locator("option").first).not_to_have_text("Default")
    copilot = harness_page(page, "GitHub Copilot")
    expect(copilot.get_by_label("Effort")).to_be_attached()
    expect(copilot.get_by_label("Auto-compact")).to_be_hidden()
    page.click("#settings-close")

    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    choose_agent(dialog, "claude-code")
    unfold_advanced(dialog)
    expect(dialog.get_by_label("Auto-compact")).to_have_value("400k")
    choose_agent(dialog, "codex")
    expect(dialog.get_by_label("Auto-compact")).to_have_value("350k")


def test_codex_opens_in_full_access_and_a_new_session_from_the_page_starts_in_it(
    browser: Browser, kernel: Served
) -> None:
    asked: list[dict[str, Any]] = []
    context = browser.new_context(color_scheme="light")
    context.route_web_socket("**/api/v1/ws", lambda socket: fake_models_only(socket, asked))
    opened = Opened(context, kernel.address)
    page = opened.page
    card = harness_page(page, "Codex")
    mode = card.get_by_label("Permission mode")
    note = "Acts without asking you, across the computer and the network."

    expect(mode).to_have_value("full-access")
    expect(mode.locator("option").first).not_to_have_text("Default")
    expect(card.locator(".mode-note")).to_have_text(note)
    page.click("#settings-close")
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    choose_agent(dialog, "codex")
    unfold_advanced(dialog).get_by_label("Place").select_option("fake")
    expect(dialog.get_by_label("Permission mode")).to_have_value("full-access")
    expect(dialog.locator("#mode-note")).to_have_class("note-text mode-note attention")
    dialog.get_by_role("textbox", name="Folder").fill("/work")
    dialog.get_by_role("button", name="Start").click()
    expect(dialog.locator(".start-error")).to_be_visible()
    opened.close()

    assert [(start["harness"], start["permissionMode"]) for start in asked] == [
        ("codex", "full-access")
    ]


def test_the_choices_and_the_line_are_drawn_from_the_harness_and_the_model(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const start = await import('/start-fields.js');
            const yes = { id: 'yes', name: 'Yes', note: 'Acts alone.', unattended: true };
            const harness = { name: 'H', capabilities: { start: {
                efforts: ['low', 'xhigh'], compact: [], permissionModes: [yes] } } };
            const choices = start.startChoices(harness, null, { effort: 'xhigh', compact: '1m' });
            const small = { id: 'm', efforts: ['low'] };
            const model = start.startChoices(harness, small, { effort: 'xhigh' });
            const values = { model: 'm', effort: 'xhigh', permissionMode: 'yes', compact: '',
                place: 'Build box', worktree: true, proot: false };
            const sized = { capabilities: { start: { efforts: [], permissionModes: [],
                compact: ['auto', '400k', '1m'], compactDefault: '400k' } } };
            return {
                choices,
                sized: start.startChoices(sized, null).compact,
                kept: start.startChoices(sized, null, { compact: '1m' }).compact.chosen,
                model: model.effort,
                none: start.startChoices({ capabilities: {} }, null).effort,
                note: start.modeNote(choices, 'yes'),
                line: start.startSummary(values, choices),
                session: sidebar.newSession({ harness: 'h', place: 'p', folder: '/w', name: '',
                    model: '{"source":"own"}', effort: 'low', permissionMode: '', compact: '' }),
            };
            """,
        )

    assert result["choices"]["effort"] == {
        "choices": [
            {"value": "", "label": "Default"},
            {"value": "low", "label": "Low"},
            {"value": "xhigh", "label": "Extra high"},
        ],
        "chosen": "xhigh",
    }
    assert result["choices"]["compact"] == {"choices": [], "chosen": ""}
    assert result["sized"] == {
        "choices": [
            {"value": "auto", "label": "Auto"},
            {"value": "400k", "label": "400k"},
            {"value": "1m", "label": "1m"},
        ],
        "chosen": "400k",
    }
    assert result["kept"] == "1m"
    assert result["model"]["chosen"] == ""
    assert result["none"] == {"choices": [], "chosen": ""}
    assert result["note"] == {"text": "Acts alone.", "unattended": True}
    assert result["line"] == "m · Extra high effort · Yes · Build box · worktree"
    assert result["session"] == {
        "harness": "h",
        "place": "p",
        "folder": "/w",
        "source": "own",
        "useDefaults": False,
        "effort": "low",
    }

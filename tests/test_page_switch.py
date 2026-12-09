"""Switching a session's agent in the page, in a browser against a kernel with three fake
harnesses named as the built-in ones: Switch agent in the head and in its menu, the agents
with the one not signed in greyed with why, the confirmation while the agent works, the
line of the agent that took over, and the warning with Resume of the earlier agent when the
new one did not start. Its screenshots go to the folder `QOQPIT_SHOTS` names."""

import os
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, LaunchRequest, Model, Usage
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_harness import CAPABILITIES, FakeHarness, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules
from tests.test_page_session_changes import Scheme

BUILT_IN = ("claude-code", "codex", "copilot")
MISSING = "the program claude was not found"
CODEX_MODEL, CLAUDE_MODEL = "gpt-6.2", "claude-opus-5-5"
TOOK_OVER = re.compile(r"^Claude Code took over from Codex · \d{1,2}:\d{2}( [AP]M)?\s*$")


class Starting(FakeHarness):
    """A harness whose launches fail while `failing` is set, as one whose program is gone."""

    failing = False

    async def launch(self, request: LaunchRequest, place: Place) -> Any:
        if self.failing:
            raise ValueError(MISSING)
        return await super().launch(request, place)


@pytest.fixture
def harness() -> FakeHarness:
    models = (Model(CODEX_MODEL, "GPT-6.2"),)
    return FakeHarness("fake", "Codex", replace(CAPABILITIES, models=models))


@pytest.fixture
def claude() -> Starting:
    models = (Model(CLAUDE_MODEL, "Opus 5.5"),)
    capabilities = replace(CAPABILITIES, models=models)
    return Starting("other", "Claude Code", capabilities, own_event_ids=True)


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness, claude: Starting) -> Iterator[Served]:
    copilot = FakeHarness("third", "GitHub Copilot")
    copilot.setup = replace(copilot.setup, login=False)

    async def prepare(kernel: Kernel) -> None:
        for plugin in BUILT_IN:
            await kernel.plugins.disable(plugin)
        kernel.contributions.add(HARNESSES, "test", claude)
        kernel.contributions.add(HARNESSES, "test", copilot)
        defaults = {"harness": "other", "model": CLAUDE_MODEL}
        await kernel.call("kernel.sessionDefaults.set", defaults)

    local = FakePlace("local", "This computer")
    with served(tmp_path / "data", free_port(), harness, prepare, local) as serving:
        yield serving


def opened(browser: Browser, kernel: Served, width: int = 1200, scheme: Scheme = "light") -> Opened:
    context = browser.new_context(
        viewport={"width": width, "height": 860}, color_scheme=scheme, locale="en-US"
    )
    return Opened(context, kernel.address)


def start(kernel: Served, harness: FakeHarness, name: str = "Fix the sign-in redirect") -> str:
    """A session on Codex that was asked to fix something and answered."""
    params = {"harness": "fake", "place": "local", "folder": "/src/acme-shop", "name": name}
    params["model"] = CODEX_MODEL
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    ask = "Fix the redirect after sign-in."
    answer = "The redirect now waits for the session cookie. All 14 auth tests pass."
    play(kernel, harness, id, Takes(ask), Says(answer, Usage("r1", CODEX_MODEL)), Finishes())
    return id


def play(kernel: Served, harness: FakeHarness, id: str, *steps: Any) -> None:
    async def work() -> None:
        harness.session(id).play(*steps)

    kernel.run(work)


def until(found: Callable[[], object], wanted: object) -> None:
    """Wait until `found()` is `wanted`; the kernel answers on its own thread."""
    deadline = time.monotonic() + 5
    while found() != wanted:
        assert time.monotonic() < deadline, f"{found()!r} is not {wanted!r}"
        time.sleep(0.05)


def chosen(opened: Opened, name: str) -> Page:
    page = opened.page
    show = page.get_by_role("button", name="Show the sidebar")
    if show.is_visible():
        show.click()
    opened.row(name).locator(".row-main").click()
    expect(page.locator("#title")).to_have_text(name)
    return page


def agents(page: Page, *, narrow: bool = False) -> None:
    """Open the agents to choose from: by the head's button, or on a phone by its menu."""
    if narrow:
        page.locator("#session-menu").click()
        page.get_by_role("menuitem", name="Switch agent…").click()
    else:
        page.locator("#session-switch").click()
    expect(page.get_by_role("menu")).to_contain_text("Agent for this conversation")


def harness_of(kernel: Served, id: str) -> str:
    found: str = kernel.call("kernel.sessions.get", {"id": id})["harness"]
    return found


def test_the_page_s_logic_says_what_can_be_switched_and_how_a_switch_failed(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        found = page.evaluate(
            """async () => {
                const s = await import('/session-switch.js');
                const plain = { id: 'a', state: 'idle', harness: 'fake' };
                return {
                    idle: s.switchOf(plain),
                    terminal: s.switchOf({ ...plain, plain: true }),
                    ended: s.switchOf({ ...plain, state: 'ended' }),
                    asleep: s.switchOf({ ...plain, state: 'sleeping' }).off,
                    busy: s.switchOf({ ...plain, switch: { state: 'starting' } }),
                    current: s.choiceLine({ current: true, model: 'claude-opus-5-5' }),
                    other: s.choiceLine({ model: 'claude-opus-5-5' }),
                    own: s.choiceLine({}),
                    off: s.choiceLine({ reason: 'not signed in on this computer' }),
                    working: s.needsConfirmation({ state: 'working' }),
                    idleAsks: s.needsConfirmation(plain),
                    asked: s.confirmation('Codex', 'Claude Code', { state: 'working' }),
                    waiting: s.confirmation('Codex', 'Claude Code', { state: 'waiting' }).lead,
                    failed: s.switchFailure({ state: 'interrupted', switch: {
                        state: 'failed', name: 'Claude Code', previousName: 'Codex',
                        reason: 'the program claude was not found',
                        asked: '2026-12-09T10:45:00Z' } }),
                    resumed: s.switchFailure({ state: 'idle', switch: { state: 'failed' } }),
                };
            }"""
        )

    assert found["idle"] == {"busy": False, "off": None}
    assert found["terminal"] is None
    assert found["ended"] is None
    assert found["asleep"] == "Wake the session to switch its agent"
    assert found["busy"] == {"busy": True, "off": "Switching agent…"}
    assert found["current"] == "Current agent · Opus 5.5"
    assert found["other"] == "Continues this conversation · Opus 5.5"
    assert found["own"] == "Continues this conversation"
    assert found["off"] == "Not signed in on this computer"
    assert (found["working"], found["idleAsks"]) == (True, False)
    assert found["asked"] == {
        "title": "Switch to Claude Code?",
        "lead": "Codex is still working. Switching ends its current work; Claude Code goes on "
        "from the conversation so far.",
    }
    assert found["waiting"].startswith("Codex is waiting for you. Switching ends")
    assert found["failed"] == {
        "lead": "Could not start Claude Code.",
        "rest": "The program claude was not found. Codex stopped; you can resume it with the "
        "same conversation.",
        "resume": "Resume Codex",
        "at": "2026-12-09T10:45:00Z",
    }
    assert found["resumed"] is None


def test_the_agents_are_offered_with_the_one_not_signed_in_greyed_and_one_takes_over(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = start(kernel, harness)
    shown = opened(browser, kernel)
    page = chosen(shown, "Fix the sign-in redirect")
    menu = page.get_by_role("menu")

    agents(page)

    rows = menu.locator(".menu-row")
    expect(rows).to_have_count(3)
    expect(rows.nth(0)).to_contain_text("Codex")
    expect(rows.nth(0)).to_contain_text("Current agent · GPT-6.2")
    expect(rows.nth(1)).to_contain_text("Continues this conversation · Opus 5.5")
    expect(rows.nth(2)).to_contain_text("GitHub Copilot")
    expect(rows.nth(2)).to_contain_text("Not signed in on this computer")
    expect(rows.nth(2)).to_have_attribute("aria-disabled", "true")
    expect(menu).to_contain_text("The new agent reads the conversation so far.")
    rows.nth(2).click(force=True)
    expect(menu).to_be_visible()
    assert harness_of(kernel, id) == "fake"

    rows.nth(1).click()

    expect(page.locator("#chat .chat-switched")).to_have_text(TOOK_OVER)
    expect(page.locator("#session-mark")).to_have_attribute("aria-label", re.compile("Claude"))
    expect(page.locator("#title")).to_have_text("Fix the sign-in redirect")
    expect(page.locator("#chat")).to_contain_text("All 14 auth tests pass.")
    assert harness_of(kernel, id) == "other"
    assert page.locator("#switch-dialog").is_visible() is False
    shown.close()


def test_a_working_agent_is_switched_only_once_the_person_confirms(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = start(kernel, harness)
    play(kernel, harness, id, Takes("Cover the expired-session case."))
    until(lambda: kernel.call("kernel.sessions.get", {"id": id})["state"], "working")
    shown = opened(browser, kernel)
    page = chosen(shown, "Fix the sign-in redirect")
    dialog = page.locator("#switch-dialog")

    agents(page)
    page.get_by_role("menuitem", name=re.compile("^Claude Code")).click()

    expect(dialog).to_be_visible()
    expect(dialog.locator("h2")).to_have_text("Switch to Claude Code?")
    expect(dialog.locator(".lead")).to_have_text(
        "Codex is still working. Switching ends its current work; Claude Code goes on from "
        "the conversation so far."
    )
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    assert harness_of(kernel, id) == "fake"

    agents(page)
    page.get_by_role("menuitem", name=re.compile("^Claude Code")).click()
    dialog.get_by_role("button", name="Switch agent").click()

    expect(page.locator("#chat .chat-switched")).to_have_text(TOOK_OVER)
    until(lambda: harness_of(kernel, id), "other")
    shown.close()


def test_a_new_agent_that_did_not_start_is_said_with_resume_of_the_earlier_one(
    browser: Browser, kernel: Served, harness: FakeHarness, claude: Starting
) -> None:
    id = start(kernel, harness)
    claude.failing = True
    shown = opened(browser, kernel)
    page = chosen(shown, "Fix the sign-in redirect")

    agents(page)
    page.get_by_role("menuitem", name=re.compile("^Claude Code")).click()

    status = page.locator("#chat .chat-status")
    expect(status).to_have_attribute("data-switch", "failed")
    expect(status).to_contain_text("Could not start Claude Code.")
    expect(status).to_contain_text(
        "The program claude was not found. Codex stopped; you can resume it with the same "
        "conversation."
    )
    expect(status.locator(".chat-warning")).to_be_visible()
    expect(status.locator(".chat-when")).to_have_text(re.compile(r"^\d{1,2}:\d{2}( [AP]M)?$"))
    expect(page.locator("#toast")).to_contain_text("Claude Code did not start")
    assert harness_of(kernel, id) == "fake"

    page.get_by_role("button", name="Resume Codex").click()

    until(lambda: kernel.call("kernel.sessions.get", {"id": id})["state"], "idle")
    expect(status).not_to_have_attribute("data-switch", "failed")
    assert "switch" not in kernel.call("kernel.sessions.get", {"id": id})
    shown.close()


def test_the_head_s_menu_offers_switch_agent_after_rename(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    start(kernel, harness)
    shown = opened(browser, kernel)
    page = chosen(shown, "Fix the sign-in redirect")

    page.locator("#session-menu").click()

    labels = page.get_by_role("menuitem").all_inner_texts()
    names = [label.strip().splitlines()[0] for label in labels]
    assert names[names.index("Rename") + 1] == "Switch agent…"
    page.get_by_role("menuitem", name="Switch agent…").click()
    expect(page.get_by_role("menu")).to_contain_text("Agent for this conversation")
    shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1200, 390])
def test_it_looks_right_in_both_themes_in_a_wide_and_a_narrow_window(  # noqa: PLR0913, PLR0917 - pytest gives the browser, kernel, harnesses, theme, width and folder
    browser: Browser,
    kernel: Served,
    harness: FakeHarness,
    claude: Starting,
    scheme: Scheme,
    width: int,
    tmp_path: Path,
) -> None:
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    narrow = width < 600
    first, second = start(kernel, harness), start(kernel, harness, "Draft the 2.4 release notes")
    play(kernel, harness, first, Takes("Cover the expired-session case."))
    shown = opened(browser, kernel, width, scheme)
    page = chosen(shown, "Fix the sign-in redirect")
    if narrow:
        expect(page.locator("#session-switch")).to_be_hidden()

    page.locator("#session-menu").click()
    page.screenshot(path=shots / f"head-menu-{scheme}-{width}.png")
    page.keyboard.press("Escape")
    agents(page, narrow=narrow)
    page.screenshot(path=shots / f"menu-{scheme}-{width}.png")
    page.get_by_role("menuitem", name=re.compile("^Claude Code")).click()
    expect(page.locator("#switch-dialog")).to_be_visible()
    page.screenshot(path=shots / f"confirm-{scheme}-{width}.png")
    page.locator("#switch-dialog").get_by_role("button", name="Switch agent").click()
    expect(page.locator("#chat .chat-switched")).to_have_text(TOOK_OVER)
    page.screenshot(path=shots / f"switched-{scheme}-{width}.png")

    claude.failing = True
    page = chosen(shown, "Draft the 2.4 release notes")
    agents(page, narrow=narrow)
    page.get_by_role("menuitem", name=re.compile("^Claude Code")).click()
    expect(page.locator("#chat .chat-status")).to_have_attribute("data-switch", "failed")
    page.locator("#toast").evaluate("(node) => { node.hidden = true; }")
    page.screenshot(path=shots / f"failed-{scheme}-{width}.png")

    fits: bool = page.evaluate(
        "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )
    assert fits
    assert harness_of(kernel, second) == "fake"
    assert shown.console == []
    shown.close()

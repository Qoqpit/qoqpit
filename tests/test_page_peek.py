"""A session's peek in the page, in a browser against a kernel with the fake harness and a
place that answers its one-shot questions: the eye among a row's actions and Space on the
focused row open the card beside the row and close it again, with the focus back on the eye;
a waiting session's card shows its question; a failure is a quiet line with Retry, and a
session never asked says why in one without it; and Open session opens the session as a click
on its row does."""

import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel.places import CommandResult
from qoqpit.testing.fake_harness import CAPABILITIES, Asks, FakeHarness, Finishes, Says, Takes
from qoqpit.testing.harness_questions import FAKE_ONE_SHOT, AnsweringPlace, answered
from tests.chat_script import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules, run

NEW = {"harness": "fake", "place": "fake", "folder": "/work"}
LINES = "About: Fixing the login flow\nLatest: The fix waits for a review"
ANSWERED = CommandResult(0, answered(LINES), b"", timed_out=False)
REFUSED = CommandResult(1, b"", b"the model is busy\n", timed_out=False)


@pytest.fixture
def answering() -> AnsweringPlace:
    return AnsweringPlace(FAKE_ONE_SHOT, ANSWERED)


@pytest.fixture
def asks() -> bool:
    """Whether the harness can be asked a question."""
    return True


@pytest.fixture
def kernel(tmp_path: Path, answering: AnsweringPlace, *, asks: bool) -> Iterator[Served]:
    one_shot = FAKE_ONE_SHOT if asks else None
    harness = FakeHarness(capabilities=replace(CAPABILITIES, one_shot=one_shot))
    with served(tmp_path / "data", free_port(), harness, place=answering) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(viewport={"width": 1280, "height": 800}), kernel.address)
    yield opened
    opened.close()


def create(kernel: Served, name: str) -> str:
    return str(kernel.call("kernel.sessions.create", {**NEW, "name": name})["id"])


def play(kernel: Served, id: str, *steps: Takes | Says | Asks | Finishes) -> None:
    async def work() -> None:
        kernel.harness.session(id).play(*steps)

    kernel.run(work)


def until(found: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not found():
        assert time.monotonic() < deadline, "the chat did not take the answer"
        time.sleep(0.05)


def talked(kernel: Served, name: str) -> str:
    """A session with one finished exchange, once its chat holds the answer."""
    id = create(kernel, name)
    play(kernel, id, Takes("Fix the login flow."), Says("Fixed it.", usage("r1")), Finishes())

    def said() -> bool:
        events = kernel.call("kernel.sessions.chat", {"id": id})["events"]
        return any(event["text"] == "Fixed it." for event in events)

    until(said)
    return id


def card(page: Page) -> Locator:
    return page.get_by_role("dialog", name="Login")


def test_the_eye_and_space_open_and_close_the_card(opened: Opened, kernel: Served) -> None:
    talked(kernel, "Login")
    page, row = opened.page, opened.row("Login")
    row.hover()
    eye = row.get_by_role("button", name='Peek at "Login"')
    eye.click()
    shown = card(page)
    expect(shown).to_be_focused()
    expect(shown.locator(".peek-state")).to_have_text("Idle · just now")
    expect(shown.get_by_role("heading", name="About")).to_be_visible()
    expect(shown).to_contain_text("Fixing the login flow")
    expect(shown).to_contain_text("The fix waits for a review")
    expect(eye).to_have_attribute("aria-expanded", "true")
    box, beside = row.bounding_box(), shown.bounding_box()
    assert box is not None
    assert beside is not None
    assert beside["x"] >= box["x"] + box["width"]
    eye.click()
    expect(shown).to_have_count(0)
    expect(eye).to_be_focused()
    expect(eye).to_have_attribute("aria-expanded", "false")

    row.locator(".row-main").focus()
    page.keyboard.press("Space")
    expect(shown).to_be_focused()
    expect(row).not_to_have_attribute("aria-current", "true")
    page.keyboard.press("Space")
    expect(shown).to_have_count(0)
    expect(row.get_by_role("button", name='Peek at "Login"')).to_be_focused()
    page.keyboard.press("Enter")
    expect(card(page)).to_be_visible()
    page.keyboard.press("Escape")
    expect(shown).to_have_count(0)
    row.get_by_role("button", name='Peek at "Login"').click()
    page.mouse.click(900, 700)
    expect(shown).to_have_count(0)
    assert opened.errors == []


def test_a_waiting_session_shows_its_question_and_opens(opened: Opened, kernel: Served) -> None:
    id = create(kernel, "Login")
    question = "Should I also fix the logout?\nIt has the same bug."
    play(kernel, id, Takes("Fix the login flow."), Asks(question, usage("r1")), Finishes())
    page, row = opened.page, opened.row("Login")
    expect(row.locator(".pill")).to_have_text("Answer")
    row.hover()
    row.get_by_role("button", name='Peek at "Login"').click()
    shown = card(page)
    expect(shown.locator(".peek-state")).to_have_text("Waiting for you · just now")
    expect(shown.locator(".peek-question")).to_have_text(question)
    expect(shown.get_by_role("heading", name="Question")).to_be_visible()
    shown.get_by_role("button", name="Open session").click()
    expect(shown).to_have_count(0)
    expect(page.locator("#title")).to_have_text("Login")


def test_a_failure_is_a_quiet_line_with_retry(
    opened: Opened, kernel: Served, answering: AnsweringPlace
) -> None:
    answering.result = REFUSED
    talked(kernel, "Login")
    page, row = opened.page, opened.row("Login")
    row.hover()
    row.get_by_role("button", name='Peek at "Login"').click()
    shown = card(page)
    expect(shown.locator(".peek-failure")).to_have_text(
        "Could not write it now: the model is busy Retry"
    )
    expect(shown.get_by_role("heading", name="About")).to_have_count(0)
    answering.result = ANSWERED
    shown.get_by_role("button", name="Retry").click()
    expect(shown).to_contain_text("Fixing the login flow")
    expect(shown.locator(".peek-failure")).to_have_count(0)
    assert len(answering.asked) == 2


@pytest.mark.parametrize("asks", [False])
def test_a_session_never_asked_says_why_in_a_quiet_line_without_retry(
    opened: Opened, kernel: Served, answering: AnsweringPlace
) -> None:
    talked(kernel, "Login")
    page, row = opened.page, opened.row("Login")
    row.hover()
    row.get_by_role("button", name='Peek at "Login"').click()
    shown = card(page)
    expect(shown.locator(".peek-failure")).to_have_text("No summary: Fake cannot be asked for one")
    expect(shown.get_by_role("button", name="Retry")).to_have_count(0)
    expect(shown.get_by_role("heading", name="About")).to_have_count(0)
    assert answering.asked == []
    assert opened.errors == []


def test_the_card_words_and_place_come_from_the_peek(browser: Browser) -> None:
    with modules(browser) as page:
        found = run(
            page,
            """
            const peek = await import('/session-peek.js');
            const now = Date.parse('2026-12-10T12:00:00Z');
            const at = (minutes) => new Date(now - minutes * 60000).toISOString();
            const read = { state: 'idle', about: 'A', thread: null, question: 'Q', error: 'busy' };
            const card = { width: 360, height: 200 };
            const room = { width: 1280, height: 800 };
            return {
              since: [0.5, 4, 90, 60 * 30, 60 * 72].map((m) => peek.sinceText(at(m), now)),
              line: peek.stateLine({ state: 'waiting', active: at(4) }, now),
              first: peek.peekParts(null, true),
              again: peek.peekParts(read, true),
              asks: peek.peekParts({ ...read, state: 'waiting' }, false).question,
              failures: [
                peek.failureLine(read, null),
                peek.failureLine(read, 'gone'),
                peek.failureLine(null, null),
              ],
              unasked: [
                peek.unaskedLine({ unasked: 'Codex cannot be asked for one' }),
                peek.unaskedLine(read),
                peek.unaskedLine(null),
              ],
              beside: peek.besideRow({ right: 260, top: 700 }, card, room),
              edge: peek.besideRow({ right: 1100, top: 10 }, card, room),
            };
            """,
        )

    assert found == {
        "since": ["just now", "4 min ago", "2 h ago", "30 h ago", "3 d ago"],
        "line": "Waiting for you · 4 min ago",
        "first": {"about": "pending", "thread": "pending", "question": None},
        "again": {"about": "A", "thread": None, "question": None},
        "asks": "Q",
        "failures": ["Could not write it now: busy", "Could not read it: gone", None],
        "unasked": ["No summary: Codex cannot be asked for one", None, None],
        "beside": {"left": 266, "top": 592},
        "edge": {"left": 912, "top": 10},
    }

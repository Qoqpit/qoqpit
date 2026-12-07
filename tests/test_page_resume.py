"""Resuming an interrupted session from the page, in a browser against a kernel with the
fake harness: Resume in the row and in the chat, off with the kernel's reason, and one
action for the interrupted sessions of a place."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import Ends, FakeHarness, Takes
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules, run

STARTED_AGAIN = "The agent was started again in this conversation."


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness()


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(), kernel.address)
    yield opened
    opened.close()


def start(kernel: Served, name: str) -> dict[str, str]:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": name}
    session: dict[str, str] = kernel.call("kernel.sessions.create", params)
    return session


def play(kernel: Served, harness: FakeHarness, id: str, *steps: Ends | Takes) -> None:
    async def work() -> None:
        harness.session(id).play(*steps)

    kernel.run(work)


def interrupted(kernel: Served, harness: FakeHarness, name: str) -> str:
    id = start(kernel, name)["id"]
    play(kernel, harness, id, Ends())
    return id


def state(kernel: Served, id: str) -> str:
    found: str = kernel.call("kernel.sessions.get", {"id": id})["state"]
    return found


def chosen(opened: Opened, name: str) -> Page:
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened.page


def test_an_interrupted_session_is_resumed_from_its_row_and_from_its_chat(
    opened: Opened, kernel: Served, harness: FakeHarness
) -> None:
    first = interrupted(kernel, harness, "Fix the login")
    second = interrupted(kernel, harness, "Write the notes")
    page = chosen(opened, "Fix the login")
    row = opened.row("Fix the login")
    expect(row.locator(".state")).to_have_text("Interrupted")
    status = page.locator("#chat .chat-status")
    expect(status.get_by_role("button", name="Resume")).to_be_visible()

    row.get_by_role("button", name="Resume Fix the login").click()

    expect(row.locator(".state")).to_have_text("Idle")
    expect(page.locator("#chat .chat-notice")).to_have_text(STARTED_AGAIN)
    expect(status.get_by_role("button", name="Resume")).to_be_hidden()
    expect(row.get_by_role("button", name="Resume Fix the login")).to_have_count(0)
    assert state(kernel, first) == "idle"

    chosen(opened, "Write the notes")
    status.get_by_role("button", name="Resume").click()
    expect(opened.row("Write the notes").locator(".state")).to_have_text("Idle")
    expect(page.locator("#chat .chat-notice")).to_have_text(STARTED_AGAIN)
    assert state(kernel, second) == "idle"
    assert harness.session(first).received == harness.session(second).received == []


def test_resume_is_off_with_the_reason_while_another_session_runs_the_conversation(
    opened: Opened, kernel: Served, harness: FakeHarness
) -> None:
    first = start(kernel, "Release planning")
    other = start(kernel, "Another planner")

    async def share() -> None:
        harness.session(other["id"]).conversation_id = first["conversation"]
        harness.session(other["id"]).play(Takes("Go on."))

    kernel.run(share)
    play(kernel, harness, first["id"], Ends())
    page = chosen(opened, "Release planning")
    row = opened.row("Release planning")
    resume = row.get_by_role("button", name="Resume Release planning")
    expect(resume).to_have_attribute("aria-disabled", "true")
    expect(resume).to_have_attribute(
        "title", "Resume Release planning: not possible, Another planner runs this conversation"
    )
    status = page.locator("#chat .chat-status")
    expect(status.locator(".chat-resume-text")).to_have_text(
        "Cannot resume: Another planner runs this conversation"
    )
    expect(status.get_by_role("button", name="Resume")).to_have_attribute("aria-disabled", "true")
    resume.click(force=True)
    status.get_by_role("button", name="Resume").click(force=True)
    expect(row.get_by_role("button", name="End Release planning")).to_be_visible()
    assert state(kernel, first["id"]) == "interrupted"

    play(kernel, harness, other["id"], Ends())
    expect(resume).not_to_have_attribute("aria-disabled", "true")
    expect(status.locator(".chat-resume-text")).to_be_hidden()


def test_the_interrupted_sessions_of_a_place_are_resumed_with_one_action(
    opened: Opened, kernel: Served, harness: FakeHarness
) -> None:
    ids = [interrupted(kernel, harness, name) for name in ("One", "Two")]
    start(kernel, "Running")
    page = opened.page
    line = page.locator(".resume-place")
    expect(line).to_have_count(1)
    expect(line.locator(".resume-place-text")).to_have_text("2 interrupted on Fake place")

    line.get_by_role("button", name="Resume all 2 interrupted sessions on Fake place").click()

    for name in ("One", "Two", "Running"):
        expect(opened.row(name).locator(".state")).to_have_text("Idle")
    expect(page.locator(".resume-places")).to_be_hidden()
    assert [state(kernel, id) for id in ids] == ["idle", "idle"]


def test_resume_is_offered_for_an_interrupted_or_unknown_session_and_grouped_by_place(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const { resumeOf, placesToResume } = await import('/session-resume.js');
            const s = (id, place, state, resumeRefused) => ({ id, place, state, resumeRefused });
            return {
              offers: [
                resumeOf(s('a', 'p', 'interrupted')),
                resumeOf(s('b', 'p', 'unknown', 'it is not known whether the agent still runs')),
                resumeOf(s('c', 'p', 'idle')),
                resumeOf(null),
              ],
              places: placesToResume([
                s('a', 'p', 'interrupted'), s('b', 'q', 'interrupted'), s('c', 'p', 'interrupted'),
                s('d', 'q', 'interrupted', 'the machine is stopped'), s('e', 'q', 'unknown'),
              ]),
            };
            """,
        )

    assert result["offers"] == [
        {"refused": None},
        {"refused": "it is not known whether the agent still runs"},
        None,
        None,
    ]
    assert result["places"] == [{"place": "p", "ids": ["a", "c"]}]

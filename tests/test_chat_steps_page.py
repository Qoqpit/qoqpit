"""The agent's work in the chat: tool calls as quiet steps that open to their input and
output, and the card of a session that ended."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests import chat_script
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import choose, create


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def test_tool_calls_are_quiet_steps_one_under_another_that_open_to_their_input(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Steps")
    chat_script.play(kernel.harness.session(id))
    choose(page, "Steps")
    run = page.locator("#chat .tools").first
    steps = run.locator("details.tool > .fold-line")
    expect(steps).to_have_count(3)
    expect(steps.first).to_have_attribute("title", "Read: src/login.py")
    # One 28 px line each, one under another with no gap.
    lines = steps.evaluate_all(
        """(lines) => lines.map((line, at) => [line.offsetHeight,
            at && Math.round(line.getBoundingClientRect().top
              - lines[at - 1].getBoundingClientRect().top)])"""
    )
    assert lines == [[28, 0], [28, 28], [28, 28]]
    bash = run.locator("details.tool").nth(2)
    expect(bash).to_have_attribute("data-outcome", "failed")
    expect(bash.locator(".fold-content")).to_be_empty()
    bash.locator(".fold-line").click()
    expect(bash.locator(".tool-input")).to_contain_text("pytest tests/test_login.py")
    expect(bash.locator(".tool-result.failed")).to_have_text("1 failed")
    edit = page.locator("#chat .tools").nth(1).locator(".fold-line")
    expect(edit).to_have_text("Editedsrc/login.py")


def test_an_ended_session_shows_a_card_that_starts_a_new_one(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Finished")
    choose(page, "Finished")
    kernel.call("kernel.sessions.end", {"id": id})
    card = page.locator(".chat-list .chat-status")
    expect(card).to_have_attribute("data-look", "ended")
    expect(card.locator(".chat-state")).to_have_text("This session ended.")
    expect(card.locator(".chat-state-note")).to_have_text("It takes no more messages.")
    card.get_by_role("button", name="New session").click()
    expect(page.locator("#create-dialog")).to_be_visible()

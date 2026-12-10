"""The agent's work in the chat: a run of tool calls as one line with its latest call that
opens to every step and each step to its input and output, and the card of a session that
ended."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness, Returns, Step, Takes
from tests import chat_script
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import choose, create, play


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def test_a_run_of_tool_calls_is_one_line_that_opens_to_its_steps_and_their_input(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Steps")
    chat_script.play(kernel.harness.session(id))
    choose(page, "Steps")
    run = page.locator("#chat .tools").first.locator("details.tool-run")
    line = run.locator(":scope > .fold-line")
    expect(line.locator(".tool-name")).to_have_text("Ran")
    expect(line.locator(".tool-hint")).to_have_text("pytest tests/test_login.py")
    expect(line.locator(".tool-more")).to_have_text("+2")
    expect(line.locator(".tool-outcome")).to_have_text("Failed")
    expect(line).to_have_attribute("title", "Bash: pytest tests/test_login.py")
    expect(run).to_have_attribute("data-outcome", "failed")
    assert line.evaluate("(line) => line.offsetHeight") == 28
    expect(run.locator("details.tool")).to_have_count(0)
    expect(line.locator(".tool-all")).to_be_hidden()
    line.click()
    expect(line.locator(".tool-all")).to_have_text("3 steps")
    expect(line.locator(".tool-all")).to_be_visible()
    expect(line.locator(".tool-name")).to_be_hidden()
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
    edit = page.locator("#chat .tools").nth(1)
    expect(edit.locator("details.tool-run")).to_have_count(0)
    expect(edit.locator("details.tool > .fold-line")).to_have_text("Editedsrc/login.py")


def test_eight_calls_show_the_last_with_seven_more_and_the_line_changes_in_place(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Busy")
    calls: list[Step] = [Takes("Look around.")]
    for at in range(8):
        calls += [
            chat_script.call("Read", {"file_path": f"src/part_{at}.py"}, f"c{at}"),
            Returns(f"c{at}", "ok"),
        ]
    play(kernel, id, *calls)
    choose(page, "Busy")
    runs = page.locator("#chat .tools")
    expect(runs).to_have_count(1)
    line = runs.locator("details.tool-run > .fold-line")
    expect(line.locator(".tool-hint")).to_have_text("src/part_7.py")
    expect(line.locator(".tool-more")).to_have_text("+7")
    expect(line.locator(".tool-name")).to_have_text("Read")
    line.click()
    steps = runs.locator("details.tool > .fold-line .tool-hint")
    expect(steps).to_have_text([f"src/part_{at}.py" for at in range(8)])
    line.click()
    expect(steps.first).to_be_hidden()

    play(kernel, id, chat_script.call("Bash", {"command": "make check"}, "c8"))
    expect(runs).to_have_count(1)
    expect(line.locator(".tool-name")).to_have_text("Running")
    expect(line.locator(".tool-hint")).to_have_text("make check")
    expect(line.locator(".tool-more")).to_have_text("+8")
    expect(runs.locator("details.tool-run")).to_have_attribute("data-outcome", "running")
    line.click()
    play(kernel, id, Returns("c8", "ok"))
    expect(line.locator(".tool-name")).to_have_text("Ran")
    expect(runs.locator("details.tool-run")).to_have_attribute("open", "")
    expect(steps).to_have_count(9)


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

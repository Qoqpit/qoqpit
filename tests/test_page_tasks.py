"""A task starts, waits and opens its synthetic conversation from the Tasks screen."""

from pathlib import Path

import pytest
from playwright.sync_api import Browser, FrameLocator, Page, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness, Finishes
from tests.kernel import free_port
from tests.page import Opened, served
from tests.test_page_screens import switch_plugin
from tests.test_session_worktrees import GitPlace, sample_repo
from tests.test_tasks import issues_file, kind_file, prepare_tasks


def tasks(page: Page) -> FrameLocator:
    page.get_by_role("button", name="Tasks", exact=True).click()
    return page.frame_locator("#screen iframe:visible")


def start_task(frame: FrameLocator, number: int, folder: Path, *, keyboard: bool = False) -> None:
    row = frame.get_by_role("listitem").filter(has_text=f"Review work {number}")
    row.get_by_role("button", name="Start").click()
    start = frame.get_by_role("dialog", name="Start task")
    expect(start.get_by_label("Agent kind")).to_have_value("task-worker")
    expect(start.get_by_label("Place")).to_have_value("fake")
    expect(start.get_by_label("Repository folder")).to_have_value(str(folder))
    if keyboard:
        start.get_by_label("Repository folder").press("Enter")
    else:
        start.get_by_role("button", name="Start").click()
    expect(start).to_be_hidden()


def test_tasks_tab_starts_queues_removes_and_opens_chat(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issues_file(tmp_path, monkeypatch)
    data, repo = tmp_path / "data", tmp_path / "sample repo"
    kind_file(data)

    async def prepare(kernel: Kernel) -> None:
        await prepare_tasks(kernel, await sample_repo(tmp_path))

    harness = FakeHarness(answer=lambda _text: [Finishes()])
    place = GitPlace(tmp_path / "worktrees")
    with served(data, free_port(), harness, prepare, place) as serving:
        opened = Opened(browser.new_context(), serving.address)
        page = opened.page
        try:
            frame = tasks(page)
            expect(frame.get_by_text("Review work 4")).to_have_count(0)
            start_task(frame, 1, repo)
            first = frame.get_by_role("listitem").filter(has_text="Review work 1")
            expect(first.get_by_text("Working", exact=True)).to_be_visible()

            start_task(frame, 2, repo, keyboard=True)
            second = frame.get_by_role("listitem").filter(has_text="Review work 2")
            expect(second.get_by_text("Waiting", exact=True)).to_be_visible()
            second.get_by_role("button", name="Remove").click()
            expect(second.get_by_text("Not started", exact=True)).to_be_visible()

            first.get_by_role("button", name="Open chat").click()
            expect(page.locator("#title")).to_have_text("example/private#1 Review work 1")
            expect(page.locator("#chat .msg.person .msg-body").first).to_contain_text(
                "Issue description."
            )

            switch_plugin(page, "Tasks")
            expect(page.get_by_role("button", name="Tasks", exact=True)).to_have_count(0)
            switch_plugin(page, "Tasks")
            frame = tasks(page)
            expect(frame.get_by_role("button", name="Open chat")).to_have_count(1)
        finally:
            opened.close()

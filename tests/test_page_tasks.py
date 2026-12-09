"""A task starts, waits and opens its synthetic conversation from the Tasks screen."""

from pathlib import Path

import pytest
from playwright.sync_api import Browser, FrameLocator, Locator, Page, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness, Finishes
from tests.kernel import free_port
from tests.page import Opened, served
from tests.test_page_screens import open_settings, switch_plugin
from tests.test_session_worktrees import GitPlace, sample_repo
from tests.test_tasks import REPO, issue, issues_file, kind_file, prepare_tasks, put_issues


def tasks(page: Page) -> FrameLocator:
    page.get_by_role("button", name="Tasks", exact=True).click()
    return page.frame_locator("#screen iframe:visible")


def add_repository(page: Page, name: str) -> Locator:
    """Add `name` as a row of GitHub repositories in Settings → Tasks; its editor."""
    rows = page.locator('.set-list[data-key="tasks.repositories"]')
    if rows.locator(".set-editor").count() == 0:
        rows.get_by_role("button", name="Add a repository").click()
    editor = rows.locator(".set-editor")
    editor.locator('input[name="repository"]').fill(name)
    editor.get_by_role("button", name="Add repository").click()
    return editor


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


@pytest.mark.parametrize(
    ("repository", "login"),
    [
        ("owner_example/private", "operator"),
        (REPO, "operator_example"),
        ("owner_example/private", "operator_example"),
        ("team-example/private-repo", "team-operator"),
    ],
    ids=["owner-only", "login-only", "both", "hyphenated"],
)
def test_tasks_lists_assigned_open_issues_for_github_accounts(
    browser: Browser,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repository: str,
    login: str,
) -> None:
    fixture = issues_file(tmp_path, monkeypatch)
    monkeypatch.setenv("QOQPIT_TASKS_LOGIN", login)
    put_issues(
        fixture,
        issue(1, "somebody"),
        issue(2, login, state="closed"),
        {**issue(3, login), "pull_request": {}},
        issue(4, login.upper()),
        repository=repository,
    )

    with served(None, free_port(), FakeHarness()) as serving:
        opened = Opened(browser.new_context(), serving.address)
        page = opened.page
        try:
            open_settings(page, "Tasks")
            add_repository(page, repository)
            expect(page.locator("#settings-saved.on")).to_have_text("Saved", timeout=2000)
            page.click("#settings-close")

            frame = tasks(page)
            frame.get_by_role("button", name="Refresh").click()
            rows = frame.get_by_role("list", name="GitHub tasks").get_by_role("listitem")
            expect(rows).to_have_count(1, timeout=2000)
            expect(rows.first).to_contain_text(f"{repository} #4")
            expect(rows.first).to_contain_text("Review work 4")
        finally:
            opened.close()


def test_tasks_keeps_the_existing_settings_and_sign_in_errors(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issues_file(tmp_path, monkeypatch)
    monkeypatch.setenv("QOQPIT_TASKS_LOGIN", "")

    with served(None, free_port(), FakeHarness()) as serving:
        opened = Opened(browser.new_context(), serving.address)
        page = opened.page
        try:
            open_settings(page, "Tasks")
            listed = page.locator('.set-list[data-key="tasks.repositories"]')
            expect(listed.locator(".set-list-empty")).to_have_text("No repositories yet.")
            editor = add_repository(page, "example/one/two")
            expect(editor.locator(".set-error")).to_contain_text(
                "is not a repository in owner/name form"
            )
            entries = page.locator('.set-list[data-key="tasks.repositories"] .set-entry')
            expect(entries).to_have_count(0)

            add_repository(page, REPO)
            expect(page.locator("#settings-saved.on")).to_have_text("Saved")
            page.click("#settings-close")
            frame = tasks(page)
            frame.get_by_role("button", name="Refresh").click()
            errors = frame.get_by_role("list", name="GitHub issues that could not be read")
            expect(errors.get_by_role("listitem")).to_have_text(
                "GitHub — GitHub CLI (gh) could not read this source. Check sign-in and access."
            )
            rows = frame.get_by_role("list", name="GitHub tasks").get_by_role("listitem")
            expect(rows).to_have_count(0)
        finally:
            opened.close()

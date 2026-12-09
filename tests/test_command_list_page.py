"""The list over the message field in a browser against a kernel with the fake harness: a
slash lists the agent's commands and skills above the field in sections, a terminal menu
marked, in both themes and on a telephone, without the chat or the field changing height;
the keys move, fill, send and close it, and it follows the cursor; a `#` lists the other
sessions and puts the chosen one's name in as the agents' messages take it."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, FloatRect, Locator, Page, expect

from qoqpit.kernel.harness_commands import Command
from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import CHANGING, FakeHarness, Finishes, Says
from tests.kernel import free_port
from tests.page import Served, regular_answers, served
from tests.test_page_compose import opened_at
from tests.test_page_session_changes import Scheme, opened_on, started
from tests.test_page_sleep import until

OFFERED = [
    Command("compact", "Summarize the conversation to free up context", built_in=True),
    Command("model", "Choose the model", built_in=True, menu=True),
    Command("review", "Review the changes on this branch", built_in=True),
    Command("release-notes", "Write release notes from merged pull requests", "skill"),
    Command("monthly-report", "Write the monthly report", "skill", plugin="acme"),
    Command("refactor", "Tidy a module without changing what it does", "skill", "$"),
]


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness(
        capabilities=CHANGING,
        answer=lambda text: [Says(f"Got {text}", Usage(f"r-{text}", "fake-small")), Finishes()],
    )


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        regular_answers(serving)
        yield serving


def offering(kernel: Served, harness: FakeHarness, name: str) -> str:
    id = started(kernel, harness, name)
    harness.session(id).offered = OFFERED
    return id


def box(element: Locator) -> FloatRect:
    found = element.bounding_box()
    assert found is not None
    return found


def rows(page: Page) -> list[str]:
    return page.locator(".suggest-row .cmd, .suggest-row .name").all_inner_texts()


def chosen(page: Page) -> list[str]:
    selected = '.suggest-row[aria-selected="true"]'
    return page.locator(f"{selected} .cmd, {selected} .name").all_inner_texts()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_slash_lists_the_commands_and_skills_above_the_field_and_moves_nothing(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Scheme
) -> None:
    id = offering(kernel, harness, "Fix the login")
    page = opened_on(browser, kernel, "Fix the login", scheme).page
    field, chat = page.locator(".chat-text"), page.locator(".chat-list")
    foot = page.locator(".chat-foot")
    field.click()
    before = (box(chat)["height"], box(foot), box(page.locator(".chat-compose")))
    field.press_sequentially("/")

    listed = page.get_by_role("listbox", name="Commands and skills")
    expect(listed).to_be_visible()
    expect(listed.locator(".suggest-head")).to_have_text(["Commands", "Skills"])
    assert rows(page) == [
        "/compact",
        "/model",
        "/review",
        "/monthly-report",
        "$refactor",
        "/release-notes",
    ]
    model = listed.get_by_role("option").nth(1)
    expect(model.locator(".tag")).to_have_text("Terminal menu")
    tag, place = box(model.locator(".tag")), box(model)
    assert place["y"] <= tag["y"]
    assert tag["y"] + tag["height"] <= place["y"] + place["height"]
    assert tag["height"] == box(listed.get_by_role("option").first.locator(".tag"))["height"]
    expect(listed.get_by_role("option").first.locator(".tag")).to_have_text("built-in")
    expect(listed.get_by_role("option").nth(3).locator(".tag")).to_have_text("acme")
    expect(listed.get_by_role("option").nth(5).locator(".tag")).to_have_text("skill")
    first = listed.get_by_role("option").first
    expect(first).to_have_attribute("aria-selected", "true")
    expect(field).to_have_attribute("aria-activedescendant", str(first.get_attribute("id")))
    expect(page.get_by_role("status").filter(has_text="fit")).to_have_text(
        "6 commands and skills fit"
    )
    assert box(listed)["y"] + box(listed)["height"] <= box(page.locator(".chat-compose"))["y"]
    assert (box(chat)["height"], box(foot), box(page.locator(".chat-compose"))) == before

    field.press_sequentially("re")
    assert rows(page) == ["/review", "$refactor", "/release-notes", "/monthly-report"]
    field.press("Tab")
    expect(field).to_have_value("/review ")
    expect(listed).to_be_hidden()
    expect(field).not_to_have_attribute("aria-activedescendant", re.compile(".+"))
    assert harness.session(id).received == []


def test_the_keys_move_fill_close_and_never_hold_back_a_message(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = offering(kernel, harness, "Keys")
    page = opened_on(browser, kernel, "Keys").page
    field, listed = page.locator(".chat-text"), page.locator(".suggest")
    field.click()

    field.press_sequentially("/mo")
    expect(listed).to_be_visible()
    assert rows(page) == ["/model", "/monthly-report"]
    assert chosen(page) == ["/model"]
    field.press("ArrowDown")
    assert chosen(page) == ["/monthly-report"]
    field.press("ArrowDown")
    assert chosen(page) == ["/model"]
    field.press("ArrowUp")
    field.press("Enter")
    expect(field).to_have_value("/monthly-report ")
    expect(listed).to_be_hidden()

    field.fill("")
    field.press_sequentially("/co")
    expect(listed).to_be_visible()
    field.press("Escape")
    expect(listed).to_be_hidden()
    expect(field).to_have_value("/co")
    field.press_sequentially("m")
    expect(listed).to_be_hidden()
    field.press("Enter")
    expect(field).to_have_value("")
    field.press_sequentially("/model")
    expect(listed).to_be_visible()
    field.press("Enter")
    expect(field).to_have_value("")
    field.press_sequentially("/zzz")
    expect(listed).to_be_hidden()
    field.press("Enter")

    expect(page.locator(".msg.person")).to_have_count(4)
    until(lambda: harness.session(id).received, ["/com", "/model", "/zzz"])


def test_the_list_opens_only_at_the_cursor_and_closes_when_it_leaves_the_word(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    offering(kernel, harness, "Cursor")
    page = opened_on(browser, kernel, "Cursor").page
    field, listed = page.locator(".chat-text"), page.locator(".suggest")
    field.click()
    field.press_sequentially("Please /re")
    expect(listed).to_be_visible()
    field.press("Home")
    expect(listed).to_be_hidden()
    field.press("End")
    expect(listed).to_be_visible()
    page.locator(".chat-list").click()
    expect(listed).to_be_hidden()
    expect(field).to_have_value("Please /re")


def test_a_hash_lists_the_other_sessions_and_puts_a_name_in_as_messages_take_it(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    for name in ("Build checks", "Bundle size check", "Docs refresh"):
        started(kernel, harness, name)
    id = offering(kernel, harness, "Release notes")
    page = opened_on(browser, kernel, "Release notes").page
    field = page.locator(".chat-text")
    field.click()
    field.press_sequentially("Ask #Bu")

    listed = page.get_by_role("listbox", name="Sessions")
    expect(listed).to_be_visible()
    expect(listed.locator(".suggest-head")).to_have_text(["Sessions"])
    assert rows(page) == ["Build checks", "Bundle size check"]
    assert chosen(page) == []
    expect(listed.get_by_role("option").first.locator(".desc")).to_have_text("Fake · Idle")
    expect(listed.locator(".session-mark")).to_have_count(2)
    field.press("Enter")
    expect(page.locator(".msg.person")).to_have_count(2)

    field.press_sequentially("Ask #bu")
    field.press("ArrowDown")
    assert chosen(page) == ["Build checks"]
    field.press("Enter")
    expect(field).to_have_value('Ask "Build checks" ')
    expect(listed).to_be_hidden()
    field.press_sequentially("#rel")
    expect(listed).to_be_hidden()
    assert harness.session(id).received == ["Ask #Bu"]


def test_on_a_telephone_each_description_wraps_under_its_name(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    offering(kernel, harness, "Narrow")
    page = opened_at(browser, kernel, "Narrow", 390).page
    field = page.locator(".chat-text")
    field.click()
    field.press_sequentially("/re")

    row = page.locator(".suggest-row").first
    expect(row).to_be_visible()
    name, about = box(row.locator(".cmd")), box(row.locator(".desc"))
    assert about["y"] >= name["y"] + name["height"] - 1
    listed = box(page.locator(".suggest"))
    assert listed["x"] >= 0
    assert listed["x"] + listed["width"] <= 390
    expect(page.locator(".suggest-keys")).to_be_hidden()


def test_a_dollar_lists_only_the_skills_taken_after_it(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    offering(kernel, harness, "Dollar")
    page = opened_on(browser, kernel, "Dollar").page
    field, listed = page.locator(".chat-text"), page.locator(".suggest")
    field.click()
    field.press_sequentially("Use $re")

    expect(listed).to_be_visible()
    assert rows(page) == ["$refactor"]
    expect(listed.locator(".suggest-head")).to_have_text(["Skills"])
    field.press("Tab")
    expect(field).to_have_value("Use $refactor ")

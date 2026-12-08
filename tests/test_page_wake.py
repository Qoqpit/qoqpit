"""A session's wake in the page, in a browser against a kernel with the fake harness: the
quiet mark in its row and the button in the header with the minutes and the text in their
tooltip, the person turning it off from either, and a wake given to the agent shown in the
chat as a quiet line, never as the person's words."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, key, place
from tests.page import Opened, Served, served
from tests.page_modules import modules, run

TEXT = "Look at the nightly build and report what failed."
SET = datetime(2026, 12, 8, 10, 5, tzinfo=UTC)


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def harness() -> FakeHarness:
    return answering()


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness, local: FakePlace) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness, place=local) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(), kernel.address)
    yield opened
    opened.close()


def start(kernel: Served, name: str) -> str:
    params = {"harness": "fake", "place": "local", "folder": "/w", "name": name}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    return id


def set_wake(kernel: Served, local: FakePlace, id: str, minutes: list[int]) -> None:
    """The session's agent sets its wake, at `SET` on the kernel's clock."""

    async def at_set() -> None:
        assert kernel.kernel is not None
        kernel.kernel.wakes.clock = lambda: SET

    kernel.run(at_set)
    kernel.call("kernel.wakes.set", {"key": key(local, id), "minutes": minutes, "text": TEXT})


def give(kernel: Served, minute: int) -> None:
    """The kernel's clock reaches `minute` of the hour, and the wakes due are given."""

    async def at_minute() -> None:
        assert kernel.kernel is not None
        kernel.kernel.wakes.clock = lambda: SET.replace(minute=minute)
        await kernel.kernel.wakes.give_due()

    kernel.run(at_minute)


def chosen(opened: Opened, name: str) -> Page:
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened.page


def test_a_wake_is_marked_in_its_row_and_header_and_the_person_turns_it_off(
    opened: Opened, kernel: Served, local: FakePlace
) -> None:
    id = start(kernel, "Night watch")
    other = start(kernel, "Writer")
    page = chosen(opened, "Night watch")
    row = opened.row("Night watch")
    header = page.locator("#session-wake")
    expect(header).to_be_hidden()

    set_wake(kernel, local, id, [40, 10])

    mark = row.locator(".wake-mark")
    expect(mark).to_have_text("Wakes at :10, :40")
    title = f"Wakes itself at :10, :40 of each hour:\n{TEXT}"
    expect(mark).to_have_attribute("title", title)
    expect(header).to_be_visible()
    expect(header).to_have_text(":10, :40")
    expect(header).to_have_attribute("title", title)
    expect(header).to_have_accessible_name("Wake at :10, :40")
    expect(opened.row("Writer").locator(".wake-mark")).to_have_count(0)

    row.get_by_role("button", name="Wake of Night watch").click()
    menu = page.get_by_role("menu", name="Wake")
    expect(menu).to_contain_text("Wakes itself at :10, :40 of each hour")
    expect(menu).to_contain_text(TEXT)
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    header.click()
    menu.get_by_role("menuitem", name="Turn off wake").click()

    expect(mark).to_have_count(0)
    expect(header).to_be_hidden()
    assert kernel.call("kernel.wakes.get", {"session": id})["wake"] is None
    assert kernel.call("kernel.sessions.get", {"id": other}).get("wake") is None


def test_a_wake_given_to_the_agent_is_a_quiet_line_in_the_chat(
    opened: Opened, kernel: Served, local: FakePlace, harness: FakeHarness
) -> None:
    id = start(kernel, "Night watch")
    page = chosen(opened, "Night watch")
    set_wake(kernel, local, id, [10])

    give(kernel, 10)

    line = page.locator("#chat .chat-wake")
    expect(line).to_have_count(1)
    expect(line).to_contain_text("Wake")
    expect(line.locator(".chat-wake-text")).to_have_text(TEXT)
    expect(line).to_have_attribute(
        "title", f"The wake this session's agent set for itself:\n{TEXT}"
    )
    expect(page.locator("#chat .msg")).to_have_count(0)
    assert len(harness.session(id).received) == 1


def test_the_wakes_words_are_drawn_from_the_session_and_the_given_text(browser: Browser) -> None:
    with modules(browser) as page:
        found = run(
            page,
            """
            const { wakeOf, wakeMinutes, wakeText } = await import('/session-wake.js');
            const wake = { minutes: [0, 5, 30], text: 'Check CI.' };
            return {
              minutes: wakeMinutes(wake),
              shown: wakeOf({ wake }),
              none: [wakeOf({}), wakeOf(null), wakeOf({ wake: null })],
              text: wakeText('[Your wake, not the person.]\\nCheck CI.\\nThen stop.'),
              plain: wakeText('Not a wake.'),
            };
            """,
        )

    assert found["minutes"] == ":00, :05, :30"
    assert found["shown"] == {
        "minutes": ":00, :05, :30",
        "when": "Wakes itself at :00, :05, :30 of each hour",
        "text": "Check CI.",
        "title": "Wakes itself at :00, :05, :30 of each hour:\nCheck CI.",
    }
    assert found["none"] == [None, None, None]
    assert found["text"] == "Check CI.\nThen stop."
    assert found["plain"] == "Not a wake."

"""A session's sleep in the page, in a browser against a kernel with the fake harness: Sleep
among its row's actions, in its row's menu and in its header, pending with Cancel sleep while
its agent works, Zzz and the line with Wake in place of the message box while it sleeps, the
reason in its chat when it cannot sleep, the idle time in Settings, and the message box's
unsent message told to the kernel."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.harnesses import Capabilities
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Takes
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules, run

CANNOT = "This session cannot sleep because Fake cannot resume a conversation. It stays awake."
IDLE = "kernel.sessions.idleSleep"
NO_RESUME = FakeHarness(capabilities=Capabilities(terminal=False, resume=False, reports_state=True))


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


def start(kernel: Served, name: str) -> str:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": name}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    return id


def play(kernel: Served, harness: FakeHarness, id: str, *steps: Takes | Finishes) -> None:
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
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened.page


def test_sleep_waits_for_the_work_in_its_row_and_header_and_is_cancelled(
    opened: Opened, kernel: Served, harness: FakeHarness
) -> None:
    id = start(kernel, "Release notes")
    page = chosen(opened, "Release notes")
    row = opened.row("Release notes")
    control = page.locator("#session-sleep")
    expect(control.get_by_role("button", name="Sleep")).to_be_visible()
    play(kernel, harness, id, Takes("Write the notes."))
    expect(row.locator(".state")).to_have_text("Working")

    row.get_by_role("button", name="Sleep Release notes").click()

    expect(row.locator(".sleep-mark")).to_have_count(1)
    expect(control).to_contain_text("Sleeps after this work")
    expect(row.get_by_role("button", name="Cancel sleep of Release notes")).to_be_visible()
    control.get_by_role("button", name="Cancel sleep").click()
    expect(row.locator(".sleep-mark")).to_have_count(0)
    expect(control.get_by_role("button", name="Sleep")).to_be_visible()

    control.get_by_role("button", name="Sleep").click()
    expect(control).to_contain_text("Sleeps after this work")
    play(kernel, harness, id, Finishes())

    expect(row.locator(".state")).to_have_text("Sleeping")
    assert kernel.call("kernel.sessions.get", {"id": id})["sleep"]["state"] == "sleeping"


def test_a_sleeping_session_shows_zzz_and_one_wake_in_place_of_the_message_box(
    opened: Opened, kernel: Served
) -> None:
    id = start(kernel, "Plan the release")
    start(kernel, "Build checks")
    page = chosen(opened, "Plan the release")
    row = opened.row("Plan the release")
    banner = page.locator("#chat .chat-sleep")
    expect(page.locator("#chat .chat-compose")).to_be_visible()

    row.locator(".row-main").click(button="right")
    page.get_by_role("menuitem", name="Sleep").click()

    expect(row.locator(".dot[data-state='sleeping']")).to_have_count(1)
    expect(row.locator(".state")).to_have_text("Sleeping")
    expect(row.get_by_role("button", name="Wake Plan the release")).to_be_visible()
    expect(page.locator("#session-sleep-mark")).to_be_visible()
    expect(page.locator("#session-sleep")).to_be_hidden()
    expect(banner).to_be_visible()
    expect(banner).to_contain_text("This session is sleeping.")
    expect(banner).to_contain_text("Put to sleep by you at ")
    expect(banner).to_contain_text("Messages from other sessions wait until you wake it.")
    expect(page.locator("#chat .chat-compose")).to_be_hidden()
    expect(page.locator("#chat .chat-status")).to_be_hidden()
    expect(opened.row("Build checks").locator(".dot[data-state='sleeping']")).to_have_count(0)

    banner.get_by_role("button", name="Wake").click()

    expect(row.locator(".state")).to_have_text("Idle")
    expect(banner).to_be_hidden()
    expect(page.locator("#chat .chat-compose")).to_be_visible()
    expect(page.locator("#session-sleep-mark")).to_be_hidden()
    expect(page.locator("#chat .chat-notice")).to_have_text(
        "The agent was started again in this conversation."
    )
    assert kernel.call("kernel.sessions.get", {"id": id}).get("sleep") is None


@pytest.mark.parametrize("harness", [NO_RESUME], ids=["no-resume"])
def test_a_session_that_cannot_sleep_says_why_in_its_chat(opened: Opened, kernel: Served) -> None:
    start(kernel, "Docs refresh")
    page = chosen(opened, "Docs refresh")

    page.locator("#session-sleep").get_by_role("button", name="Sleep").click()

    line = page.locator("#chat .chat-sleep-refused")
    expect(line).to_have_count(1)
    expect(line.locator("strong")).to_have_text("This session cannot sleep")
    expect(line.locator(".chat-sleep-refused-text")).to_have_text(CANNOT)
    expect(opened.row("Docs refresh").locator(".state")).to_have_text("Idle")
    expect(page.locator("#chat .chat-compose")).to_be_visible()


def test_the_idle_time_is_chosen_in_settings(opened: Opened, kernel: Served) -> None:
    page = opened.page
    page.click("#open-settings")
    row = page.locator(f'.set-row[data-key="{IDLE}"]')
    expect(row).to_contain_text("Sleep idle sessions after")
    field = row.get_by_role("combobox")
    expect(field.locator("option")).to_have_text(
        ["Off", "15 minutes", "30 minutes", "60 minutes", "2 hours"]
    )

    field.select_option("Off")

    until(lambda: kernel.call("kernel.settings.get", {"key": IDLE})["value"], 0)


def test_an_unsent_message_in_the_box_is_told_to_the_kernel(opened: Opened, kernel: Served) -> None:
    id = start(kernel, "Fix login redirect")
    page = chosen(opened, "Fix login redirect")

    def drafts() -> set[str]:
        async def read() -> set[str]:
            assert kernel.kernel is not None
            return set(kernel.kernel.sleeps.drafts.get(id, set()))

        found: set[str] = kernel.run(read)
        return found

    page.locator("#chat textarea").fill("Half a thought")
    until(lambda: len(drafts()), 1)
    page.locator("#chat textarea").fill("")
    until(lambda: len(drafts()), 0)


def test_the_sleeps_words_are_drawn_from_the_session(browser: Browser) -> None:
    with modules(browser) as page:
        found = run(
            page,
            """
            const sleep = await import('/session-sleep.js');
            const { sleepOf, sleepingWords, idleWords, refusedParts } = sleep;
            const time = () => '10:52';
            return {
              offers: [
                sleepOf({ state: 'idle' }),
                sleepOf({ state: 'working', sleep: { state: 'pending', by: 'person' } }),
                sleepOf({ state: 'sleeping', sleep: { state: 'sleeping', by: 'idle' } }),
                sleepOf({ state: 'sleeping', resumeRefused: 'the machine is stopped' }),
                sleepOf({ state: 'interrupted' }),
                sleepOf({ state: 'ended' }),
                sleepOf({ plain: true, state: 'idle' }),
                sleepOf(null),
              ],
              person: sleepingWords({ by: 'person', since: 'x' }, time),
              idle: sleepingWords({ by: 'idle', since: 'x', idle: 60 }, time),
              hours: idleWords(120),
              parts: refusedParts('This session cannot sleep because X. It stays awake.'),
            };
            """,
        )

    assert found["offers"] == [
        {"state": "awake"},
        {"state": "pending", "by": "person"},
        {"state": "sleeping", "by": "idle", "refused": None},
        {"state": "sleeping", "by": "person", "refused": "the machine is stopped"},
        None,
        None,
        None,
        None,
    ]
    assert found["person"] == (
        "Put to sleep by you at 10:52. Messages from other sessions wait until you wake it."
    )
    assert found["idle"] == (
        "Fell asleep by itself after 60 minutes idle at 10:52. A message from another session "
        "wakes it."
    )
    assert found["hours"] == "2 hours"
    assert found["parts"] == ["This session cannot sleep", " because X. It stays awake."]

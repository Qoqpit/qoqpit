"""The context ring after the name in the session's head, in a browser against a kernel with
the fake harness: the share beside it, the share and the sizes in its tooltip, its colour
near the point where the agent compacts by itself with the meaning in words, the agent's own
share without a window, no ring without either, a compaction asked for from its panel shown
while it runs and ended with its sizes, one that waits while the agent works and is
withdrawn, and a refusal with its reason."""

import re
from collections.abc import Iterator
from pathlib import Path

import anyio
import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.harness_context import Context
from qoqpit.kernel.harnesses import ChangeOutcome, Usage
from qoqpit.testing.fake_harness import COMPACTS, FakeHarness, Finishes, Says, Takes
from tests.kernel import free_port
from tests.page import Served, served
from tests.test_page_session_changes import PARAMS, Scheme, opened_on

WINDOW, LIMIT = 200_000, 167_000


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness(capabilities=COMPACTS)


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def measured(kernel: Served, harness: FakeHarness, id: str, context: Context) -> None:
    """The harness reads `context` at the end of a turn, as it does after each reply."""
    harness.session(id).measured = context

    async def turn() -> None:
        usage = Usage(f"r-{context.used}", "fake-small", effort="low")
        harness.session(id).play(Takes("Go on"), Says("Done.", usage), Finishes())

    kernel.run(turn)


def started(kernel: Served, harness: FakeHarness, name: str, context: Context) -> str:
    id: str = kernel.call("kernel.sessions.create", PARAMS | {"name": name})["id"]
    measured(kernel, harness, id, context)
    return id


def ring_panel(page: Page) -> Page:
    page.locator("#context-ring").click()
    expect(page.locator("#context-panel")).to_be_visible()
    return page


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_ring_shows_the_share_and_the_sizes_and_changes_colour_near_the_limit(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Scheme
) -> None:
    id = started(kernel, harness, "Long talk", Context(41_400, WINDOW, LIMIT))
    opened = opened_on(browser, kernel, "Long talk", scheme)
    ring = opened.page.locator("#context-ring")
    expect(ring).to_be_visible()
    expect(ring).to_have_attribute(
        "title", "Context 21% full\n41.4k of 200k tokens\nThe agent compacts by itself at 167k."
    )
    expect(ring.locator(".context-pct")).to_have_text("21%")
    expect(ring).to_have_attribute("data-level", "normal")
    normal = ring.evaluate("ring => getComputedStyle(ring).color")

    measured(kernel, harness, id, Context(150_000, WINDOW, LIMIT))
    expect(ring).to_have_attribute("data-level", "near")
    expect(ring).to_have_attribute("aria-label", re.compile("Close to the point where the agent"))
    near = ring.evaluate("ring => getComputedStyle(ring).color")
    measured(kernel, harness, id, Context(170_000, WINDOW, LIMIT))
    expect(ring).to_have_attribute("data-level", "full")
    full = ring.evaluate("ring => getComputedStyle(ring).color")
    page = ring_panel(opened.page)
    expect(page.locator(".context-share")).to_have_text("Context 85% full")
    expect(page.locator(".context-note.full")).to_have_text(
        "At the point where the agent compacts by itself."
    )
    page.reload()
    expect(page.locator("#context-ring")).to_have_attribute("data-level", "full")
    assert len({normal, near, full}) == 3
    opened.close()


def test_the_ring_goes_while_a_plugins_tab_covers_the_session_and_comes_back_with_it(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    started(kernel, harness, "Long talk", Context(20_000, WINDOW, LIMIT))
    opened = opened_on(browser, kernel, "Long talk")
    page = opened.page
    ring = page.locator("#context-ring")
    expect(ring.locator(".context-pct")).to_have_text("10%")

    page.locator(".screen-tab", has_text="Tasks").click()
    expect(page.locator("#title")).to_have_text("Tasks")
    expect(ring).to_be_hidden()
    page.locator("#show-sessions").click()
    expect(page.locator("#title")).to_have_text("Long talk")
    expect(ring.locator(".context-pct")).to_have_text("10%")
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_without_a_window_the_ring_shows_the_agent_s_own_share_and_what_it_is_of(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Scheme
) -> None:
    id = started(kernel, harness, "On auto", Context(45_943, None, share=11, share_of="compaction"))
    opened = opened_on(browser, kernel, "On auto", scheme)
    ring = opened.page.locator("#context-ring")
    expect(ring).to_have_attribute(
        "title",
        "Context 11% full\n45.9k tokens\n"
        "A share of the size at which the agent compacts by itself, which it chooses itself.",
    )
    expect(ring).to_have_attribute("data-level", "normal")
    measured(kernel, harness, id, Context(60_000, None, share=85, share_of="compaction"))
    expect(ring).to_have_attribute("data-level", "near")
    expect(ring).to_have_attribute("aria-label", re.compile("Close to the point where the agent"))
    measured(kernel, harness, id, Context(60_000, None, share=95, share_of="window"))
    expect(ring).to_have_attribute("data-level", "normal")
    expect(ring).to_have_attribute("aria-label", re.compile("whole context window, not of"))
    opened.close()


def test_without_a_window_there_is_no_ring(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    started(kernel, harness, "Unknown window", Context(30_000, None))
    opened = opened_on(browser, kernel, "Unknown window")
    expect(opened.page.locator("#title")).to_have_text("Unknown window")
    expect(opened.page.locator("#context-ring")).to_be_hidden()
    opened.close()


def test_a_compaction_from_the_panel_is_shown_while_it_runs_and_ends_with_its_sizes(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Compact me", Context(150_000, WINDOW, LIMIT))
    session = harness.session(id)

    async def hold() -> None:
        session.holding = anyio.Event()

    kernel.run(hold)
    session.outcomes = [ChangeOutcome("applied", before=150_000, after=20_500)]
    opened = opened_on(browser, kernel, "Compact me", width=640)
    page = ring_panel(opened.page)
    page.get_by_role("button", name="Compact now").click()
    expect(page.locator(".context-making")).to_have_text(
        "The agent is compacting the conversation."
    )
    expect(page.locator("#context-ring")).to_have_class("context-ring compacting")
    box = page.locator("#context-panel").bounding_box()
    assert box is not None
    assert box["x"] + box["width"] <= 640

    session.measured = Context(20_500, WINDOW, LIMIT)

    async def release() -> None:
        assert session.holding is not None
        session.holding.set()

    kernel.run(release)
    expect(page.locator(".context-outcome")).to_have_text("Compacted from 150k to 20.5k tokens.")
    expect(page.locator("#context-ring")).to_have_attribute("data-level", "normal")
    expect(page.locator("#context-ring")).not_to_have_class("context-ring compacting")
    assert [(c.kind, c.value) for c in session.changed] == [("compaction", "now")]
    opened.close()


def test_a_compaction_waits_while_the_agent_works_and_can_be_withdrawn(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Busy", Context(100_000, WINDOW, LIMIT))

    async def busy() -> None:
        harness.session(id).play(Takes("Keep going"))

    kernel.run(busy)
    opened = opened_on(browser, kernel, "Busy")
    page = ring_panel(opened.page)
    page.get_by_role("button", name="Compact now").click()
    waiting = page.locator("#context-panel .change-waiting")
    expect(waiting).to_contain_text("Compact now")
    expect(waiting).to_contain_text("Waits until the agent is idle.")
    waiting.get_by_role("button", name="Withdraw").click()
    expect(waiting).to_have_count(0)
    expect(page.get_by_role("button", name="Compact now")).to_be_enabled()
    assert harness.session(id).changed == []
    opened.close()


def test_a_refused_compaction_says_why(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Refused", Context(9_000, WINDOW, LIMIT))
    harness.session(id).outcomes = [ChangeOutcome("refused", "There is nothing to compact yet.")]
    opened = opened_on(browser, kernel, "Refused")
    page = ring_panel(opened.page)
    page.get_by_role("button", name="Compact now").click()
    outcome = page.locator(".context-outcome")
    expect(outcome).to_have_text("Not compacted: There is nothing to compact yet.")
    expect(outcome).to_have_class("context-outcome failed")
    opened.close()

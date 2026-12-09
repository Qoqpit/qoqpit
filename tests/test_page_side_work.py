"""What the agent does beside its answers, in a browser against a kernel with the fake
harness: a compaction it began by itself as the working line, with its time and who began
it at what share of the context; its end as a quiet separator with the time it ended, the
shares before and after and how long it took; and a command left in the background after
the answer as a framed row with its own time, while the session is idle and the message box
sends; in both themes, in a wide and a narrow window. The line's logic is checked alone."""

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.harness_context import Context
from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Step, Takes
from qoqpit.testing.side_work_steps import (
    BeginsCompacting,
    Compacts,
    EndsInBackground,
    StartsInBackground,
)
from tests.kernel import free_port
from tests.page import Served, served
from tests.page_modules import modules
from tests.test_page_session_changes import PARAMS, Scheme, opened_on

WINDOW, LIMIT = 200_000, 167_000
NAME = "Release notes 4.2"
ASKED = "How long did this week's builds take?"
ANSWER = (
    "All four builds since Monday passed their checks. Build 187 took 6 min 10 s, a minute "
    "longer than 184, because the end-to-end tests now run in two browsers."
)
TABLE = "Now add the build times to the notes as a table."
COMMAND = "npm run compare-builds"
DONE = (
    "Added the table under the summary. I started `npm run compare-builds` in the background "
    "to check the times against main."
)


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness(name="Claude Code")


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


@pytest.fixture
def shots(tmp_path: Path) -> Path:
    """Where the screenshots go: the folder `QOQPIT_SHOTS` names, for a person to look at."""
    folder = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path / "shots")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def play(kernel: Served, harness: FakeHarness, id: str, *steps: Step) -> None:
    async def played() -> None:
        harness.session(id).play(*steps)

    kernel.run(played)


def usage(reply: str) -> Usage:
    return Usage(reply, "fake-small", effort="low")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 560])
def test_a_compaction_by_itself_and_a_command_left_in_the_background(
    browser: Browser, kernel: Served, shots: Path, scheme: Scheme, width: int
) -> None:
    harness = kernel.harness
    id: str = kernel.call("kernel.sessions.create", PARAMS | {"name": NAME})["id"]
    harness.session(id).measured = Context(164_000, WINDOW, LIMIT)
    play(kernel, harness, id, Takes(ASKED), Says(ANSWER, usage("r1")), Finishes())
    opened = opened_on(browser, kernel, NAME, scheme)
    page = opened.page
    page.set_viewport_size({"width": width, "height": 720})
    status = page.locator(".chat-status")
    expect(page.locator("#context-ring .context-pct")).to_have_text("82%")

    play(kernel, harness, id, Takes(TABLE), BeginsCompacting("auto"))
    expect(status.locator(".chat-state")).to_have_text("Compacting the conversation")
    expect(status.locator(".chat-doing")).to_have_attribute(
        "title", "Started by Claude Code at 82% of the context"
    )
    expect(status.locator(".chat-elapsed")).to_have_text(re.compile(r"^[1-9]\d*s$"))
    page.screenshot(path=shots / f"compacting-{scheme}-{width}.png")

    harness.session(id).measured = Context(42_000, WINDOW, LIMIT)
    play(kernel, harness, id, Compacts(164_000, 42_000))
    line = page.locator(".chat-compacted")
    expect(line).to_have_text(
        re.compile(r"^Compacted automatically at [^·]+ · context 82% → 21% · took \d+s$")
    )
    expect(line.locator(".chat-sep-sub")).to_have_text(re.compile(r"^· context 82% → 21%"))
    expect(status.locator(".chat-state")).not_to_have_text("Compacting the conversation")
    page.screenshot(path=shots / f"compacted-{scheme}-{width}.png")

    started = StartsInBackground("command", COMMAND, "b1", usage("r2"))
    play(kernel, harness, id, started, Says(DONE, usage("r3")), Finishes())
    row = page.locator(".chat-bg-row")
    expect(row).to_have_count(1)
    expect(row.locator(".chat-bg-label")).to_have_text("Running in the background")
    expect(row.locator(".chat-bg-what")).to_have_text(COMMAND)
    expect(row.locator(".chat-bg-time")).to_have_text(re.compile(r"^\d+s$"))
    expect(row).to_have_attribute("aria-label", f"Running in the background: {COMMAND}")
    expect(status).to_be_hidden()
    expect(opened.row(NAME).locator(".dot")).to_have_attribute("data-state", "idle")
    expect(page.get_by_role("button", name="Send")).to_be_visible()
    fits: bool = row.evaluate("(node) => node.scrollWidth <= node.clientWidth + 1")
    page.screenshot(path=shots / f"background-{scheme}-{width}.png")

    play(kernel, harness, id, EndsInBackground("b1"))
    expect(row).to_have_count(0)
    assert fits
    assert opened.console == []
    opened.close()


def logic(page: Page, body: str) -> Any:
    return page.evaluate(
        f"""async () => {{
            const {{ startedBy, background }} = await import('/chat-activity.js');
            const {{ noticeLine, clock }} = await import('/chat-elements.js');
            {body}
        }}"""
    )


def test_who_began_a_compaction_and_its_line_with_the_time_it_ended(browser: Browser) -> None:
    with modules(browser) as page:
        found = logic(
            page,
            """
            const context = { used: 164000, window: 200000, limit: 167000 };
            const own = { used: 50000, window: null, share: 82, shareOf: 'compaction' };
            const at = new Date(Date.UTC(2026, 11, 9, 9, 40)).toISOString();
            const line = (id, text) => noticeLine({ id, text, at }).textContent;
            const shares = 'context 82% → 21%';
            const tasks = [{ id: 'b1', kind: 'command', label: 'npm test', since: at }];
            return [
              startedBy('auto', { context }, 'Claude Code'),
              startedBy('auto', { context: own }, 'Codex'),
              startedBy('auto', { context: null }, 'Codex'),
              startedBy('manual', { context }, 'Codex'),
              startedBy(null, { context }, 'Codex'),
              line('notice-compaction-a', `Compacted automatically · ${shares} · took 14s`),
              line('notice-compaction-b', 'Compacted the conversation'),
              line('notice-other', 'Model set to Fake large for this session.'),
              clock(at),
              background({ state: 'idle', work: { background: tasks } }).map((task) => task.id),
              background({ state: 'ended', work: { background: tasks } }),
              background({ state: 'idle' }),
            ];
            """,
        )

    hour = found[8]
    assert found[:5] == [
        "Started by Claude Code at 82% of the context",
        "Started by Codex at 82% of the context",
        "Started by Codex",
        "Started on request",
        None,
    ]
    assert found[5:8] == [
        f"Compacted automatically at {hour} · context 82% → 21% · took 14s",
        f"Compacted the conversation at {hour}",
        "Model set to Fake large for this session.",
    ]
    assert found[9:] == [["b1"], [], []]

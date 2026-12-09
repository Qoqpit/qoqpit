"""The chat's activity line in a browser against a kernel with the fake harness: the moving
mark, the turn's time and the running tool call cut in its middle at a narrow width, the
same time after a reload and on a second page, still for a person who asked for less motion,
and the turn's length on its answer once it ends, with nothing in the chat moved. A restart
of the kernel opens the session again, which the harness contract checks
(`qoqpit.testing.harness_activity`)."""

import json
import re
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import Calls, FakeHarness, Finishes, Returns, Says, Takes
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_page_session_changes import PARAMS, Scheme

COMMAND = "uv run --locked pytest -q tests/test_page_activity.py -k the_line_follows_the_turn"
USED = Usage("r1", "fake-small", fresh_input=10, output=3)
TOOK = re.compile(r"^Worked for (?:(\d+)m )?(\d+)s$")


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness()


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def started(kernel: Served, harness: FakeHarness, name: str) -> str:
    """A session whose agent runs `COMMAND`, which has not returned yet."""
    id: str = kernel.call("kernel.sessions.create", PARAMS | {"name": name})["id"]

    async def turn() -> None:
        call = Calls("Bash", json.dumps({"command": COMMAND}), "c1", USED)
        harness.session(id).play(Takes("Run the activity test"), call)

    kernel.run(turn)
    return id


def opened_on(
    browser: Browser, kernel: Served, name: str, scheme: Scheme = "light", *, less: bool = False
) -> Opened:
    context = browser.new_context(
        color_scheme=scheme,
        viewport={"width": 640, "height": 720},
        reduced_motion="reduce" if less else "no-preference",
    )
    opened = Opened(context, kernel.address)
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened


def motion(page: Page) -> str:
    mark = page.locator(".chat-status .chat-spin")
    return str(mark.evaluate("mark => getComputedStyle(mark).animationName"))


def seconds(page: Page) -> int:
    elapsed = page.locator(".chat-elapsed")
    expect(elapsed).to_have_text(re.compile(r"^\d+s$"))
    return int(elapsed.inner_text().removesuffix("s"))


def took(page: Page) -> int:
    """The seconds the answer's separator gives the finished turn, in the line's form."""
    mark = page.locator(".msg.agent .msg-took")
    expect(mark).to_have_text(TOOK)
    shown = TOOK.match(mark.inner_text())
    assert shown is not None
    return int(shown[1] or 0) * 60 + int(shown[2])


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_line_follows_the_turn_and_keeps_its_time(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Scheme
) -> None:
    began = time.monotonic()
    id = started(kernel, harness, "Tests")
    opened = opened_on(browser, kernel, "Tests", scheme)
    page = opened.page
    status = page.locator(".chat-list .chat-status")
    expect(status.locator(".chat-state")).to_have_text("Working")
    expect(status.get_by_role("button", name="Esc to stop")).to_be_visible()
    expect(page.locator(".chat-foot .chat-status")).to_have_count(0)
    first = status.evaluate("status => status.offsetHeight")
    doing = status.locator(".chat-doing")
    expect(doing).to_have_attribute("title", f"Bash: {COMMAND}")
    words = doing.locator(".chat-doing-words")
    shown = words.inner_text()
    assert shown.startswith("uv run")
    assert shown.endswith("the_turn")
    assert "…" in shown
    assert words.evaluate("words => words.scrollWidth <= words.clientWidth")
    assert motion(page) == "chat-pulse"
    expect(status.get_by_role("status")).to_have_text("The agent is working.")
    time.sleep(1.2)
    before = seconds(page)
    page.reload()
    page.locator(".row", has_text="Tests").locator(".row-main").click()
    assert seconds(page) >= max(before, 1)
    second = opened_on(browser, kernel, "Tests", scheme, less=True)
    assert abs(seconds(second.page) - seconds(page)) <= 1
    assert motion(second.page) == "none"
    second.close()
    # The mark keeps one height while it is shown: two lines, its time ticking.
    assert status.evaluate("status => status.offsetHeight") == first
    room = page.locator(".chat-list").evaluate("list => list.clientHeight")
    ticked = seconds(page)

    async def finish() -> None:
        session = harness.session(id)
        session.play(Returns("c1", "1 passed"), Says("The test passes.", USED), Finishes())

    kernel.run(finish)
    ended = time.monotonic()
    expect(status.locator(".chat-state")).to_have_text("Idle")
    expect(status).to_be_hidden()
    # The turn ran from before it was started to after it finished, past the last tick seen.
    assert ticked <= took(page) <= ended - began
    assert page.locator(".chat-list").evaluate("list => list.clientHeight") == room
    opened.close()

"""A session whose agent is not signed in, in a browser against a kernel with the fake harness: its
row ends in Sign in with where to sign in for its tooltip, its head says Not signed in under its
name in place of the state's words, in sight in the quiet head, the chat's line says so with
where to sign in, and a message sent meanwhile waits in the chat until the agent is signed in,
then goes; in both themes, in a wide window and on a telephone. Its screenshots go to the folder
`QOQPIT_SHOTS` names."""

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, SignedOut, Step, Takes
from tests.chat_script import usage
from tests.kernel import free_port
from tests.page import Opened, Served, regular_answers, served, show_sidebar
from tests.sessions import IN_A_TERMINAL
from tests.test_page_session_changes import Scheme

NAME = "Release notes 4.2"
REASON = (
    "Sign in on Build server: run /login in GitHub Copilot's terminal. "
    "Messages sent meanwhile wait until then."
)
KEPT = "Add the build times to the notes as a table."


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    answer: list[Step] = [Says("Added the table under the summary.", usage("r2")), Finishes()]
    harness = FakeHarness("fake", "GitHub Copilot", IN_A_TERMINAL, lambda _text: answer)
    with served(tmp_path / "data", free_port(), harness) as serving:
        regular_answers(serving)
        yield serving


@pytest.fixture
def shots(tmp_path: Path) -> Path:
    folder = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path / "shots")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def play(kernel: Served, id: str, *steps: Step) -> None:
    async def played() -> None:
        kernel.harness.session(id).play(*steps)

    kernel.run(played)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1200, 390])
def test_a_session_not_signed_in_says_where_to_sign_in_and_keeps_the_message(
    browser: Browser, kernel: Served, shots: Path, scheme: Scheme, width: int
) -> None:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": NAME}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    play(kernel, id, Takes("Summarise this week's builds."), Says("All four passed.", usage("r1")))
    play(kernel, id, Finishes(), SignedOut(REASON))
    context = browser.new_context(viewport={"width": width, "height": 760}, color_scheme=scheme)
    opened = Opened(context, kernel.address)
    page = opened.page
    show_sidebar(page)
    row = opened.row(NAME)
    expect(row.locator(".pill")).to_have_text("Sign in")
    title = re.compile(rf"^Not signed in: {re.escape(REASON)}")
    expect(row.locator(".row-main")).to_have_attribute("title", title)
    expect(row.locator(".row-facts .state")).to_have_text("Not signed in")
    if width < 600:
        page.screenshot(path=shots / f"sign-in-sidebar-{scheme}-{width}.png")
    row.locator(".row-main").click()
    expect(page.locator("#title")).to_have_text(NAME)
    asks = page.locator("#session-asks")
    expect(asks).to_be_visible()
    expect(asks).to_have_text("Not signed in")
    expect(asks).to_have_attribute("title", REASON)
    expect(page.locator("#session-state")).to_be_hidden()
    assert asks.evaluate("element => getComputedStyle(element).opacity") == "1"
    expect(page.locator("#session-dot")).to_have_attribute("title", f"Not signed in: {REASON}")
    status = page.locator(".chat-status")
    expect(status.locator(".chat-state")).to_have_text("Not signed in")
    expect(status.locator(".chat-state-note")).to_have_text(REASON)
    expect(status.locator(".chat-state-note")).to_be_visible()

    page.locator("#chat .chat-text").fill(KEPT)
    page.get_by_role("button", name="Send").click()
    kept = page.locator(".msg.person.waiting .msg-body")
    expect(kept).to_have_text([KEPT])
    assert kernel.harness.session(id).received == []
    page.screenshot(path=shots / f"sign-in-{scheme}-{width}.png")

    play(kernel, id, Finishes())
    expect(kept).to_have_count(0)
    expect(page.locator(".msg.person .msg-body").last).to_have_text(KEPT)
    expect(page.locator(".msg.agent .msg-body").last).to_have_text(
        "Added the table under the summary."
    )
    expect(asks).to_be_hidden()
    assert kernel.harness.session(id).received[-1] == KEPT
    opened.close()

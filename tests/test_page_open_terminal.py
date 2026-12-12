"""A session that waits for an answer in its terminal, in a browser against a kernel with the
fake harness: while its chat shows alone, the chat's line under the conversation offers Open
the terminal, which shows the terminal beside the chat and goes; in both themes, in a wide
window and on a telephone, where the terminal takes the room. Its screenshots go to the
folder `QOQPIT_SHOTS` names."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import AsksPermission, FakeHarness, Step, Takes
from tests.chat_script import usage
from tests.head import expect_view, view_button
from tests.kernel import free_port
from tests.page import Opened, Served, regular_answers, served, show_sidebar
from tests.sessions import IN_A_TERMINAL
from tests.test_page_session_changes import Scheme

NAME = "Usage panel"


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    harness = FakeHarness("fake", "Claude Code", IN_A_TERMINAL, lambda _text: [])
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
def test_a_wait_in_the_terminal_offers_the_terminal_to_a_chat_shown_alone(
    browser: Browser, kernel: Served, shots: Path, scheme: Scheme, width: int
) -> None:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": NAME}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    asked = AsksPermission("Bash", '{"command": "npm test"}', "c1", usage("r1"))
    play(kernel, id, Takes("Run the tests."), asked)
    context = browser.new_context(viewport={"width": width, "height": 760}, color_scheme=scheme)
    opened = Opened(context, kernel.address)
    page = opened.page
    show_sidebar(page)
    opened.row(NAME).locator(".row-main").click()
    expect(page.locator("#title")).to_have_text(NAME)
    if width > 600:
        view_button(page, "Chat").click()
    expect_view(page, "Chat")
    button = page.get_by_role("button", name="Open the terminal")
    expect(button).to_be_visible()
    page.screenshot(path=shots / f"open-terminal-{scheme}-{width}.png")
    button.click()
    expect(page.locator("#terminal")).to_be_visible()
    expect_view(page, "Chat and terminal" if width > 600 else "Terminal")
    if width > 600:
        expect(button).to_be_hidden()
    page.screenshot(path=shots / f"open-terminal-opened-{scheme}-{width}.png")
    assert opened.console == []

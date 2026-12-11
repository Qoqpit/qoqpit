"""The agent's work in the chat, as in the Ona cockpit: no step in the conversation, only the
person's messages and the agent's answers, while the line under Working shows the turn's
latest call alone, named as each harness's plugin gives it (Codex's from the lines Codex
writes), and changes with the next; and the card of a session that ended."""

import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio
import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.harnesses import LaunchRequest
from qoqpit.testing.fake_harness import Calls, FakeHarness, Finishes, Returns, Says, Step, Takes
from qoqpit.testing.harness_events import take
from tests import chat_script
from tests.codex import EXEC_PATCH, EXEC_RUN, EXEC_SEARCH, CodexPlace, codex
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import Scheme, choose, create, play
from tests.test_codex import launched

ASKED = "Why does the login fail?"
ANSWER = "The form sends the password **twice**; the check now runs once."
CLAUDE_CODE = [
    ("Read", {"file_path": "src/login.py"}),
    ("Bash", {"command": "pytest -q tests/test_login.py", "description": "Run the tests"}),
    ("Edit", {"file_path": "src/login.py", "old_string": "retry(login)", "new_string": ""}),
]
COPILOT = [
    ("view", {"path": "src/login.py"}),
    ("bash", {"command": "pytest -q tests/test_login.py", "description": "Run the tests"}),
    ("edit", {"path": "src/login.py", "old_str": "retry(login)", "new_str": ""}),
]
SHOWN = {
    "claude-code": [
        ("Read", "src/login.py"),
        ("Bash", "pytest -q tests/test_login.py"),
        ("Edit", "src/login.py"),
    ],
    "copilot": [
        ("view", "src/login.py"),
        ("bash", "pytest -q tests/test_login.py"),
        ("edit", "src/login.py"),
    ],
    "codex": [
        ("exec_command", "git status --short"),
        ("web search", "codex code mode exec"),
        ("apply_patch", "src/app.py"),
    ],
}


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


@pytest.fixture
def shots(tmp_path: Path) -> Path:
    """Where the screenshots go: the folder `QOQPIT_SHOTS` names, for a person to look at."""
    folder = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path / "shots")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def codex_calls() -> list[tuple[str, str]]:
    """The tool and input of each `exec` call, as the Codex plugin reads them from the lines
    Codex writes for a command, a web search and a patch."""

    async def read() -> list[tuple[str, str]]:
        place, harness = CodexPlace(), codex()
        running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
        codes = (EXEC_RUN, EXEC_SEARCH, EXEC_PATCH)
        used = chat_script.usage("r1")
        played = [Calls("exec", code, f"c{at}", used) for at, code in enumerate(codes)]
        async with harness.open(running, place) as session:
            events = session.events()
            await driver.play(Takes(ASKED), *played)
            got = await take(events, 1 + len(codes))
        return [(event.tool or "", event.text) for event in got if event.kind == "tool-call"]

    with ThreadPoolExecutor(1) as reading:
        return reading.submit(anyio.run, read).result(timeout=30)


def calls(harness: str) -> list[tuple[str, str]]:
    if harness == "codex":
        return codex_calls()
    given = CLAUDE_CODE if harness == "claude-code" else COPILOT
    return [(tool, json.dumps(value)) for tool, value in given]


def call(made: tuple[str, str], at: int) -> Calls:
    return Calls(made[0], made[1], f"c{at}", chat_script.usage("r1"))


@pytest.mark.parametrize("harness", ["claude-code", "copilot", "codex"])
def test_a_turn_of_several_calls_folds_into_steps_and_its_latest_call_shows_under_working(
    opened: Opened, kernel: Served, harness: str
) -> None:
    page = opened.page
    made = calls(harness)
    shown = SHOWN[harness]
    id = create(kernel, "Login")
    play(kernel, id, Takes(ASKED), Says(chat_script.SAID_BETWEEN, chat_script.usage("r1")))
    choose(page, "Login")
    status = page.locator(".chat-list .chat-status")
    doing = status.locator(".chat-doing")
    expect(status.locator(".chat-state")).to_have_text("Working")
    expect(doing).to_be_visible()
    expect(doing).to_have_text("")
    chat = page.locator("#chat .chat-items")
    expect(chat.locator(".msg-body")).to_have_text([ASKED, chat_script.SAID_BETWEEN])

    for at, each in enumerate(made):
        play(kernel, id, call(each, at))
        tool, words = shown[at]
        expect(doing.locator(".chat-doing-tool")).to_have_text(tool)
        expect(doing.locator(".chat-doing-words")).to_have_text(words)
        expect(doing).to_have_attribute("title", f"{tool}: {words}")
        # The call shows under Working; in the conversation, only in the folded steps.
        visible = page.locator("#chat").get_by_text(words, exact=True).filter(visible=True)
        expect(visible).to_have_count(1)
        expect(chat.locator(".msg-body")).to_have_text([ASKED, chat_script.SAID_BETWEEN])
        expect(chat.locator(":scope > :not(.msg)")).to_have_count(1)
        expect(chat.locator(":scope > .chat-steps:not([open]) > summary")).to_contain_text(
            "1 step" if at == 0 else f"{at + 1} steps"
        )
        play(kernel, id, Returns(f"c{at}", "ok"))
        expect(doing.locator(".chat-doing-words")).to_have_text(words)

    play(kernel, id, Says(ANSWER, chat_script.usage("r2")), Finishes())
    expect(status).to_be_hidden()
    said = [ASKED, chat_script.SAID_BETWEEN, ANSWER.replace("**", "")]
    expect(chat.locator(".msg-body")).to_have_text(said)
    expect(chat.locator(":scope > :not(.msg)")).to_have_count(1)
    expect(chat.locator(":scope > .chat-steps:not([open])")).to_have_count(1)
    for _, words in shown:
        visible = page.locator("#chat").get_by_text(words, exact=True).filter(visible=True)
        expect(visible).to_have_count(0)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_the_line_under_working_on_a_desktop_and_a_telephone(
    browser: Browser, kernel: Served, shots: Path, scheme: Scheme, width: int
) -> None:
    made = codex_calls()
    id = create(kernel, "Docs")
    steps: list[Step] = [Takes("Look up how code mode runs commands.")]
    steps += [Says(chat_script.SAID_BETWEEN, chat_script.usage("r1")), call(made[0], 0)]
    play(kernel, id, *steps, Returns("c0", "ok"), call(made[1], 1))
    context = browser.new_context(color_scheme=scheme, viewport={"width": width, "height": 720})
    opened = Opened(context, kernel.address)
    page = opened.page
    choose(page, "Docs")
    doing = page.locator(".chat-list .chat-status .chat-doing")
    expect(doing.locator(".chat-doing-words")).to_have_text("codex code mode exec")
    expect(page.locator("#chat .chat-items > :not(.msg)")).to_have_count(1)
    expect(page.locator("#chat .chat-items > .chat-steps > summary")).to_contain_text("2 steps · ")
    line = page.locator(".chat-list .chat-status")
    assert line.evaluate("(line) => line.scrollWidth <= line.clientWidth + 1")
    page.screenshot(path=shots / f"working-{scheme}-{width}.png")
    play(kernel, id, Returns("c1", "ok"), Says(ANSWER, chat_script.usage("r2")), Finishes())
    expect(line).to_be_hidden()
    page.screenshot(path=shots / f"answered-{scheme}-{width}.png")
    assert opened.console == []
    opened.close()


def test_an_ended_session_shows_a_card_that_starts_a_new_one(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Finished")
    choose(page, "Finished")
    kernel.call("kernel.sessions.end", {"id": id})
    card = page.locator(".chat-list .chat-status")
    expect(card).to_have_attribute("data-look", "ended")
    expect(card.locator(".chat-state")).to_have_text("This session ended.")
    expect(card.locator(".chat-state-note")).to_have_text("It takes no more messages.")
    card.get_by_role("button", name="New session").click()
    expect(page.locator("#create-dialog")).to_be_visible()

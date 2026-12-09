"""What the kernel told a session's agent about a note, in a browser against a kernel with
the fake harness: a quiet line for each change of a note it holds, and for attaching and
detaching, naming who did it, the note and its version, never the person's words."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, key, place
from tests.page import Opened, Served, served
from tests.page_modules import modules, run

# The drawings of the page's icons named.
ICONS = """async (names) => {
    const { icon } = await import('/icons.js');
    return names.map((name) => icon(name).innerHTML);
}"""


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def kernel(tmp_path: Path, local: FakePlace) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), answering(), place=local) as serving:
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


def taken(kernel: Served, session: str, count: int) -> None:
    """Wait until the session's agent took `count` notices of the kernel."""
    deadline = time.monotonic() + 5
    while True:
        chat = kernel.call("kernel.sessions.chat", {"id": session})
        told = [e for e in chat["events"] if e["sender"]["kind"] == "kernel"]
        if len(told) >= count and not chat["waiting"]:
            return
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_changes_attaching_and_detaching_are_quiet_lines_in_the_holders_chat(
    opened: Opened, kernel: Served, local: FakePlace
) -> None:
    planner, worker = start(kernel, "Build checks"), start(kernel, "Release notes")
    mine = key(local, planner)
    params = {"key": mine, "title": "Release checklist", "content": "<p>Tests.</p>"}
    kernel.call("kernel.notes.create", params)
    kernel.call("kernel.notes.attach", {"id": "release-checklist", "session": worker})
    taken(kernel, worker, 1)
    write = {"key": mine, "id": "release-checklist", "content": "<p>Docs.</p>", "base": 1}
    kernel.call("kernel.notes.write", write)
    taken(kernel, worker, 2)
    kernel.call("kernel.notes.detach", {"id": "release-checklist", "session": worker})

    opened.row("Release notes").locator(".row-main").click()

    lines = opened.page.locator("#chat .chat-note")
    expect(lines.locator(".chat-note-text")).to_have_text(
        [
            "You attached Release checklist. The agent can read it and write to it.",
            "Build checks updated Release checklist to version 2.",
            "You detached Release checklist. The agent no longer has it.",
        ]
    )
    expect(lines.nth(1).locator("strong")).to_have_text(["Build checks", "Release checklist"])
    expect(lines.nth(1)).to_have_attribute(
        "title",
        'What the agent was told:\n[Session "Build checks" changed the note "Release checklist" '
        "(release-checklist); it is at version 2. Show it with "
        '"$QOQPIT_MESSAGES/qoqpit-note" show release-checklist before you write it again.]',
    )
    expect(lines.locator("time")).to_have_count(3)
    expect(opened.page.locator("#chat .msg")).to_have_count(0)
    drawn = opened.page.evaluate(ICONS, ["attach-note", "file", "detach-note"])
    assert [line.locator("svg").inner_html() for line in lines.all()] == drawn

    opened.row("Build checks").locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text("Build checks")
    expect(opened.page.locator("#chat .chat-note")).to_have_count(0)


def test_the_notices_words_are_read_from_what_the_agent_was_told(browser: Browser) -> None:
    with modules(browser) as page:
        found = run(
            page,
            """
            const { noteNotice, noticeWords } = await import('/note-notice.js');
            const told = [
              '[Session "Build checks" changed the note "Plan" (plan); it is at version 4.]',
              '[The person restored version 1 of the note "Plan" (plan); it is at version 5.]',
              '[Another client changed the note "Plan" (plan); it is at version 6. Show it.]',
              '[The person started the note "Plan" (plan) for this session. Show it.]',
              'Not a notice.',
            ];
            const marked = ([words, strong]) => (strong ? `*${words}*` : words);
            return told.map((text) => {
              const parts = noteNotice(text);
              return parts && noticeWords(parts).map(marked).join('');
            });
            """,
        )

    assert found == [
        "*Build checks* updated *Plan* to version 4.",
        "You restored version 1 of *Plan* as version 5.",
        "Another client updated *Plan* to version 6.",
        "You started *Plan* for this session.",
        None,
    ]

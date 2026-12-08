"""The walk through the person's earlier messages in the page, against a kernel with the
fake harness: the keys, a text of several lines, the draft, a reload, another page, older
parts of a long conversation and a restart of the kernel."""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from playwright.sync_api import Browser, Locator, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness, Says, Takes
from tests import chat_script
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import NEW, choose, create, play, sent_from

TURNS = 40


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(), kernel.address)
    yield opened
    opened.close()


def texts(events: list[dict[str, Any]]) -> list[str]:
    return [event["text"] for event in events]


def cursor(box: Locator) -> int:
    at: int = box.evaluate("(box) => box.selectionStart")
    return at


def test_arrows_recall_the_sessions_own_messages_and_leave_the_draft_alone(
    browser: Browser, opened: Opened, kernel: Served
) -> None:
    page = opened.page
    other, id = create(kernel, "Other"), create(kernel, "Release notes")
    choose(page, "Release notes")
    box = page.locator(".chat-text")
    for text in ("First question", "Line one\nLine two"):
        box.fill(text)
        box.press("Enter")
        expect(box).to_have_value("")
    sent_from(kernel, other, id, "From the other session")
    spoken = {"id": id, "text": "Spoken question", "instruction": "Answer briefly."}
    kernel.call("kernel.sessions.send", spoken)
    play(kernel, id, Says("Noted.", chat_script.usage("r1")))
    expect(page.locator(".msg.agent", has_text="Noted.")).to_have_count(1)

    box.fill("Half typed")
    box.press("ArrowUp")
    expect(box).to_have_value("Spoken question")
    box.press("ArrowUp")
    expect(box).to_have_value("Line one\nLine two")
    assert cursor(box) == 0
    box.press("ArrowDown")
    expect(box).to_have_value("Line one\nLine two")
    assert cursor(box) == len("Line one\n")
    box.press("ArrowDown")
    expect(box).to_have_value("Spoken question")
    box.press("ArrowUp")
    box.press("ArrowUp")
    expect(box).to_have_value("First question")
    box.press("ArrowUp")
    expect(box).to_have_value("First question")

    page.reload()
    expect(box).to_have_value("Half typed")
    expect(page.locator(".msg.agent", has_text="Noted.")).to_have_count(1)
    box.press("ArrowUp")
    expect(box).to_have_value("Spoken question")
    box.press("ArrowDown")
    expect(box).to_have_value("Half typed")

    elsewhere = Opened(browser.new_context(), kernel.address)
    choose(elsewhere.page, "Release notes")
    there = elsewhere.page.locator(".chat-text")
    expect(there).to_have_value("")
    expect(elsewhere.page.locator(".msg.agent", has_text="Noted.")).to_have_count(1)
    there.press("ArrowUp")
    expect(there).to_have_value("Spoken question")
    elsewhere.close()


def test_in_a_text_of_several_lines_the_arrows_move_the_cursor_until_its_edge(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    create(kernel, "Several lines")
    choose(page, "Several lines")
    box = page.locator(".chat-text")
    box.fill("Sent before")
    box.press("Enter")
    expect(page.locator(".msg.person", has_text="Sent before")).to_have_count(1)

    draft = "Draft line one\nDraft line two"
    box.fill(draft)
    box.press("ArrowUp")
    expect(box).to_have_value(draft)
    assert cursor(box) < len("Draft line one\n")
    box.press("ArrowUp")
    expect(box).to_have_value("Sent before")
    box.press("ArrowDown")
    expect(box).to_have_value(draft)
    assert cursor(box) == len(draft)
    box.press("ArrowDown")
    expect(box).to_have_value(draft)


def test_walking_back_reads_older_parts_of_a_long_conversation(browser: Browser) -> None:
    harness = FakeHarness()

    async def long_conversation(kernel: Kernel) -> None:
        created = await kernel.call("kernel.sessions.create", {**NEW, "name": "Long"})
        harness.session(created["id"]).play(*chat_script.long_steps(TURNS))
        last = f"Answer {TURNS - 1}: the part is **fine**."
        params = {"id": created["id"], "limit": 1}
        while True:
            if texts((await kernel.call("kernel.sessions.chat", params))["events"]) == [last]:
                return
            await anyio.sleep(0.02)

    with served(None, free_port(), harness, long_conversation) as kernel:
        opened = Opened(browser.new_context(), kernel.address)
        page = opened.page
        choose(page, "Long")
        last = f"Answer {TURNS - 1}: the part is fine."
        expect(page.locator(".msg.agent .msg-body").last).to_have_text(last)
        drawn = page.locator(".chat-items > *").count()
        box = page.locator(".chat-text")
        for turn in reversed(range(TURNS)):
            box.press("ArrowUp")
            expect(box).to_have_value(f"Question {turn}")
        box.press("ArrowUp")
        expect(box).to_have_value("Question 0")
        assert page.locator(".chat-items > *").count() == drawn
        opened.close()


def test_the_history_outlasts_a_restart_of_the_kernel(browser: Browser, tmp_path: Path) -> None:
    data, harness = tmp_path / "data", FakeHarness()
    with served(data, free_port(), harness) as first:
        id = create(first, "Kept")
        first.call("kernel.sessions.send", {"id": id, "text": "Before the restart"})
        play(first, id, Takes("Before the restart"), Says("Done.", chat_script.usage("r1")))
        expected = ["Before the restart", "Done."]
        while texts(first.call("kernel.sessions.chat", {"id": id})["events"]) != expected:
            time.sleep(0.02)

    with served(data, free_port(), harness) as restarted:
        opened = Opened(browser.new_context(), restarted.address)
        page = opened.page
        choose(page, "Kept")
        expect(page.locator(".msg.agent", has_text="Done.")).to_have_count(1)
        box = page.locator(".chat-text")
        box.press("ArrowUp")
        expect(box).to_have_value("Before the restart")
        opened.close()

"""The chat in a browser against a kernel with the fake harness and a scripted conversation:
what is drawn, loading in parts, following, sending, drafts and the session's state."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import anyio
import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.chat_records import Sender
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Delivery
from qoqpit.kernel.input_confirmation import INPUT_RECOVERY, FileBoundary, WaitingInput
from qoqpit.kernel.places import InputUncertainError
from qoqpit.testing.fake_harness import AsksPermission, FakeHarness, Says, Takes
from tests import chat_script
from tests.kernel import free_port
from tests.page import Opened, Served, regular_answers, served
from tests.test_page import PAGE_FILES, SECOND

Scheme = Literal["light", "dark"]
NEW = {"harness": "fake", "place": "fake", "folder": "/work"}
PYTHON_COLOURS = ("vendor/highlight/core.js", "vendor/highlight/languages/python.js")
"""What the page loads to colour the scripted answer's block of Python."""


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness()


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        regular_answers(serving)
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def create(kernel: Served, name: str) -> str:
    id: str = kernel.call("kernel.sessions.create", {**NEW, "name": name})["id"]
    return id


def play(kernel: Served, id: str, *steps: Any) -> None:
    async def work() -> None:
        kernel.harness.session(id).play(*steps)

    kernel.run(work)


def sent_from(kernel: Served, other: str, id: str, text: str) -> None:
    """Give the session's agent a message from the session `other`, as the kernel gives
    one sent by another session's agent, here without its header."""

    async def work() -> None:
        assert kernel.kernel is not None
        await kernel.kernel.sessions.send(id, text, Sender(kind="session", session=other))

    kernel.run(work)


def choose(page: Page, name: str) -> None:
    page.locator(".row", has_text=name).locator(".row-main").click()


def list_metrics(page: Page) -> dict[str, float]:
    metrics: dict[str, float] = page.locator(".chat-list").evaluate(
        "(l) => ({ top: l.scrollTop, height: l.scrollHeight, client: l.clientHeight })"
    )
    return metrics


def at_end(page: Page) -> bool:
    metrics = list_metrics(page)
    return metrics["height"] - metrics["top"] - metrics["client"] <= 2


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_scripted_conversation_shows_words_and_markdown_and_folds_tool_calls(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    other, id = create(kernel, "Review the API"), create(kernel, "Fix the login flow")
    chat_script.play(kernel.harness.session(id))
    text = "Please also check the logout form."
    sent_from(kernel, other, id, text)
    play(kernel, id, Takes(text))
    opened = Opened(browser.new_context(color_scheme=scheme), kernel.address)
    page = opened.page
    choose(page, "Fix the login flow")

    chat = page.locator("#chat")
    expect(chat.locator(".msg.person .msg-body").first).to_have_text("Why does the login fail?")
    expect(chat.locator(".msg .msg-body")).to_have_text(
        [
            "Why does the login fail?",
            chat_script.SAID_BETWEEN,
            re.compile("sends the password"),
            chat_script.FOLLOW_UP,
            chat_script.MARKUP,
            text,
        ]
    )
    steps = chat.locator(".chat-items > .chat-steps")
    expect(chat.locator(".chat-items > :not(.msg)")).to_have_count(2)
    expect(steps.locator("summary")).to_have_text(["3 steps · Read, Grep, Bash", "1 step · Edit"])
    expect(steps.first.locator(".chat-steps-list")).not_to_be_visible()
    steps.first.locator("summary").click()
    expect(steps.first.locator(".chat-step-words")).to_have_text(
        ["src/login.py", "retry", "pytest tests/test_login.py"]
    )
    expect(steps.first.locator(".chat-step.failed .chat-step-tool")).to_have_text("Bash")
    answer = chat.locator(".msg.agent .markdown", has_text="sends the password")
    expect(answer.locator("strong")).to_have_text("twice")
    expect(answer.locator("pre code.language-python")).to_contain_text("def login(form):")
    card = answer.locator(".code-block")
    expect(card.locator(".code-head .code-language")).to_have_text("python")
    expect(card.locator("pre code .hljs-keyword").first).to_have_text("def")
    raised = {"light": "rgb(255, 255, 255)", "dark": "rgb(38, 38, 38)"}[scheme]
    expect(card.locator("pre")).to_have_css("background-color", raised)
    expect(answer.locator("a")).to_have_attribute("href", "https://example.com/guide")
    markup = chat.locator(".msg.agent", has_text="Shown as text")
    expect(markup.locator(".msg-body")).to_have_text(chat_script.MARKUP)
    expect(markup.locator("script, img")).to_have_count(0)
    from_other = chat.locator(".msg.session")
    expect(from_other.locator(".msg-from")).to_have_text("From Review the API")
    expect(from_other.locator(".msg-body")).to_have_text(text)
    assert page.evaluate("window.ran") is None
    background = chat.locator(".msg.person .msg-body").first.evaluate(
        "(body) => getComputedStyle(body).backgroundColor"
    )
    expect(page.locator("html")).to_have_attribute("data-theme", scheme)
    assert background.startswith({"light": "rgba(0, 0, 0,", "dark": "rgba(255, 255, 255,"}[scheme])

    origin = kernel.address.rstrip("/")
    api = {f"{origin}/api/v1", f"ws://{origin.removeprefix('http://')}/api/v1/ws"}
    static = {f"{origin}/{name}" for name in (*PAGE_FILES, *PYTHON_COLOURS)}
    assert set(opened.requests) <= api | static, set(opened.requests) - api - static
    assert opened.console == []
    opened.close()


LONG_TURNS = 1200


def watch_chat_opening(page: Page, id: str, last: str) -> None:
    page.evaluate(
        """({ id, last }) => {
            const sessions = document.getElementById('sessions');
            const chat = document.getElementById('chat');
            function start(event) {
                const row = event.target.closest('.row-main')?.closest('.row');
                if (row?.dataset.id !== id) return;
                sessions.removeEventListener('click', start, true);
                const observer = new MutationObserver(() => {
                    const messages = chat.querySelectorAll('.chat-items .msg.agent .msg-body');
                    const newest = messages[messages.length - 1];
                    if (newest?.textContent.trim() !== last || !newest.getClientRects().length) {
                        return;
                    }
                    observer.disconnect();
                    requestAnimationFrame(() => {
                        window.chatOpening = { milliseconds: performance.now() - event.timeStamp };
                    });
                });
                observer.observe(chat, { childList: true, subtree: true });
            }
            sessions.addEventListener('click', start, true);
        }""",
        {"id": id, "last": last},
    )


def test_a_long_conversation_opens_within_a_second_and_older_parts_keep_the_reading_place(
    browser: Browser,
) -> None:
    harness = FakeHarness()

    async def long_conversation(kernel: Kernel) -> None:
        created = await kernel.call("kernel.sessions.create", {**NEW, "name": "Long"})
        harness.session(created["id"]).play(*chat_script.long_steps(LONG_TURNS))
        last = f"Answer {LONG_TURNS - 1}: the part is **fine**."
        params = {"id": created["id"], "limit": 1}
        while True:
            latest = (await kernel.call("kernel.sessions.chat", params))["events"]
            if [event["text"] for event in latest] == [last]:
                return
            await anyio.sleep(0.02)

    with served(None, free_port(), harness, long_conversation) as kernel:
        id = kernel.call("kernel.sessions.list")["sessions"][0]["id"]
        assert count_events(kernel, id) == 3 * LONG_TURNS
        opened = Opened(browser.new_context(), kernel.address)
        page = opened.page
        expect(page.locator(".row", has_text="Long")).to_be_visible()

        last = f"Answer {LONG_TURNS - 1}: the part is fine."
        watch_chat_opening(page, id, last)
        choose(page, "Long")
        # Give Playwright time to read the measurement made in the browser.
        opening = page.wait_for_function("() => window.chatOpening", timeout=5 * SECOND)
        elapsed: float = opening.json_value()["milliseconds"]
        assert 0 <= elapsed < SECOND, f"The conversation opened in {elapsed:.1f} ms"
        expect(page.locator(".chat-earlier")).to_be_visible()
        assert at_end(page)

        drawn = page.locator(".chat-items > *").count()
        before = page.locator(".chat-list").evaluate(
            """(list) => {
                window.anchor = list.querySelector('.chat-items').firstElementChild;
                list.scrollTop = 0;
                return window.anchor.getBoundingClientRect().top;
            }"""
        )
        expect(page.locator(".chat-items > *")).not_to_have_count(drawn)
        after = page.evaluate("() => window.anchor.getBoundingClientRect().top")
        assert abs(after - before) < 2
        assert list_metrics(page)["top"] > 0
        opened.close()


def count_events(kernel: Served, id: str) -> int:
    """The number of events of a conversation, read in parts as the page does."""
    count, before = 0, None
    while True:
        params = {"id": id, "limit": 500} | ({"before": before} if before else {})
        page = kernel.call("kernel.sessions.chat", params)
        count += len(page["events"])
        if not page["more"]:
            return count
        before = page["events"][0]["id"]


def test_new_output_follows_at_the_bottom_and_leaves_a_reader_who_scrolled_up_alone(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Busy")
    play(kernel, id, *chat_script.long_steps(20))
    choose(page, "Busy")
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Answer 19: the part is fine.")
    assert at_end(page)

    play(kernel, id, Takes("More"), Says("Following.", chat_script.usage("f1")))
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Following.")
    page.wait_for_function(
        "() => { const l = document.querySelector('.chat-list');"
        " return l.scrollHeight - l.scrollTop - l.clientHeight <= 2; }"
    )

    page.locator(".chat-list").evaluate("(l) => { l.scrollTop = l.scrollHeight / 2; }")
    page.wait_for_timeout(100)
    before = list_metrics(page)["top"]
    play(kernel, id, Says("Not followed.", chat_script.usage("f1")))
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Not followed.")
    expect(page.locator(".chat-latest")).to_be_visible()
    assert list_metrics(page)["top"] == before

    page.locator(".chat-latest").click()
    expect(page.locator(".chat-latest")).to_be_hidden()
    assert at_end(page)


def test_a_message_to_a_working_agent_shows_once_waiting_until_the_agent_takes_it(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Working")
    play(kernel, id, Takes("Start"))
    choose(page, "Working")
    expect(page.locator(".chat-state")).to_have_text("Working")

    page.fill(".chat-text", "Also the tests")
    page.press(".chat-text", "Enter")
    expect(page.locator(".chat-text")).to_have_value("")
    message = page.locator(".msg", has_text="Also the tests")
    expect(message).to_have_count(1)
    expect(message).to_have_class("msg person waiting")
    expect(message.locator(".msg-mark")).to_have_text("Queued · sends when the agent is done")
    expect(message).to_have_css("opacity", "1")

    play(kernel, id, Takes("Also the tests"))
    expect(message).to_have_class("msg person")
    expect(message).to_have_count(1)
    expect(message.locator(".msg-mark")).to_have_count(0)


def test_unconfirmed_delivery_keeps_the_message_in_the_chat_and_out_of_the_draft(
    opened: Opened, kernel: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = opened.page
    id = create(kernel, "Waiting for confirmation")
    attempts: list[str] = []

    async def uncertain(text: str) -> Delivery:
        attempts.append(text)
        if text == "Earlier message":
            return "queued"
        raise InputUncertainError("tmux did not confirm the input")

    monkeypatch.setattr(kernel.harness.session(id), "send", uncertain)
    choose(page, "Waiting for confirmation")
    page.fill(".chat-text", "Earlier message")
    page.press(".chat-text", "Enter")
    earlier = page.locator(".msg", has_text="Earlier message")
    expect(earlier).to_have_class("msg person waiting")
    page.fill(".chat-text", "Did this arrive?")
    page.press(".chat-text", "Enter")
    expect(page.locator(".chat-unsent")).to_have_text(
        "The message may have reached the terminal. Later messages wait for it. "
        "Check the conversation. If the message is missing, submit the full draft in the terminal. "
        "If you cleared it, copy the exact waiting text from the conversation into the terminal "
        "and press Enter. Ending the terminal clears the waiting messages."
    )
    expect(page.locator(".chat-text")).to_have_value("")
    expect(page.locator(".chat-notice")).to_have_count(0)
    message = page.locator(".msg", has_text="Did this arrive?")
    expect(message).to_have_class("msg person waiting")

    play(kernel, id, Takes("Earlier message"))
    expect(earlier).to_have_class("msg person")
    expect(page.locator(".chat-unsent")).to_be_visible()
    expect(message).to_have_class("msg person waiting")

    play(kernel, id, Takes("Did this arrive?"))
    expect(message).to_have_count(1)
    expect(message).to_have_class("msg person")
    expect(page.locator(".chat-unsent")).to_be_hidden()
    assert attempts == ["Earlier message", "Did this arrive?"]


def test_a_deferred_notice_is_visible_beside_waiting_messages(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Deferred message")
    play(kernel, id, Takes("Start"))
    choose(page, "Deferred message")
    page.fill(".chat-text", "Still waiting")
    page.press(".chat-text", "Enter")
    waiting = page.locator(".msg.waiting .msg-body")
    expect(waiting).to_have_text("Still waiting")

    async def report() -> None:
        assert kernel.kernel is not None
        await kernel.kernel.sessions.chats.notice(id, INPUT_RECOVERY)

    kernel.run(report)
    expect(page.locator(".chat-notice")).to_have_text(INPUT_RECOVERY)
    expect(waiting).to_have_text("Still waiting")
    expect(page.locator(".chat-text")).to_have_value("")


def test_removing_one_waiting_message_shows_the_uncertain_input_warning_first(
    opened: Opened, kernel: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = opened.page
    id, other = create(kernel, "Receiver"), create(kernel, "Sender")

    async def hold(message: WaitingInput) -> Delivery:
        if message.text == "Check the transcript":
            assert await message.begin_paste(FileBoundary("/fake/log", size=15))
            await message.unconfirmed()
            raise InputUncertainError("tmux did not confirm the Enter")
        return "queued"

    monkeypatch.setattr(kernel.harness.session(id), "try_input", hold)
    choose(page, "Receiver")
    for text in ("Check the transcript", "Keep this one"):
        page.fill(".chat-text", text)
        page.press(".chat-text", "Enter")
    expect(page.locator(".msg.person.waiting .msg-body", has_text="Keep this one")).to_be_visible()
    sent_from(kernel, other, id, "Other agent's message")
    row = page.locator(".msg.waiting", has_text="Check the transcript")
    expect(row.locator(".msg-body")).to_have_text("Check the transcript")
    alert = page.locator(".chat-unsent")
    expect(alert).to_contain_text(
        "clear any leftover draft in the terminal, then use Remove on this message."
    )
    button = row.get_by_role("button", name="Remove waiting message")
    expect(button).to_have_accessible_description(
        "Check the terminal before removing this message. A draft left there can join "
        "the next message. This message may still appear in the conversation."
    )
    button.click()
    expect(row).to_have_count(0)
    expect(alert).to_be_hidden()
    remaining = page.locator(".msg.waiting")
    expect(remaining.locator(".msg-body")).to_have_text(["Keep this one", "Other agent's message"])
    expect(remaining.get_by_role("button", name="Remove waiting message")).to_have_count(1)
    waiting = kernel.call("kernel.sessions.chat", {"id": id})["waiting"]
    assert [event["text"] for event in waiting] == ["Keep this one", "Other agent's message"]


def test_a_draft_belongs_to_its_session_through_switching_and_a_reload(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    first, second = create(kernel, "First"), create(kernel, "Second")
    choose(page, "First")
    page.fill(".chat-text", "Draft for the first")
    choose(page, "Second")
    expect(page.locator(".chat-text")).to_have_value("")
    page.fill(".chat-text", "Sent to the second")
    page.press(".chat-text", "Enter")
    expect(page.locator(".msg", has_text="Sent to the second")).to_have_count(1)

    choose(page, "First")
    expect(page.locator(".chat-text")).to_have_value("Draft for the first")
    page.reload()
    expect(page.locator(".chat-text")).to_have_value("Draft for the first")
    other = opened.context.new_page()
    other.goto(kernel.address)
    choose(other, "Second")
    choose(page, "First")
    page.fill(".chat-text", "Changed in the first tab")
    choose(other, "First")
    expect(other.locator(".chat-text")).to_have_value("Changed in the first tab")
    assert kernel.harness.session(second).received == ["Sent to the second"]
    assert kernel.harness.session(first).received == []


def test_drafts_typed_in_two_tabs_keep_each_others_and_follow_the_newest(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    create(kernel, "First")
    create(kernel, "Second")
    other = opened.context.new_page()
    other.goto(kernel.address)
    choose(page, "First")
    page.fill(".chat-text", "First, from tab A")
    choose(other, "Second")
    other.fill(".chat-text", "Second, from tab B")
    choose(other, "First")
    other.fill(".chat-text", "First, rewritten in tab B")

    choose(page, "Second")
    expect(page.locator(".chat-text")).to_have_value("Second, from tab B")
    page.fill(".chat-text", "Second, rewritten in tab A")
    choose(page, "First")
    expect(page.locator(".chat-text")).to_have_value("First, rewritten in tab B")

    other.reload()
    choose(other, "Second")
    expect(other.locator(".chat-text")).to_have_value("Second, rewritten in tab A")
    choose(other, "First")
    expect(other.locator(".chat-text")).to_have_value("First, rewritten in tab B")


def test_the_state_line_stops_a_turn_and_says_when_the_terminal_waits_for_the_person(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Asking")
    choose(page, "Asking")
    expect(page.locator(".chat-state")).to_have_text("Idle")
    expect(page.locator(".chat-status")).to_be_hidden()
    expect(page.locator(".chat-stop")).to_be_hidden()

    play(kernel, id, Takes("Go"))
    working = page.locator(".chat-list .chat-status")
    expect(working).to_have_attribute("data-look", "working")
    expect(working.locator(".chat-spin")).to_be_visible()
    expect(page.locator(".chat-foot .chat-status")).to_have_count(0)
    working.get_by_role("button", name="Esc to stop").click()
    expect(page.locator(".chat-notice")).to_have_text("The turn was stopped.")
    assert kernel.harness.session(id).stops == 1

    play(kernel, id, AsksPermission("Bash", '{"command": "make"}', "p1", chat_script.usage("p")))
    expect(page.locator(".chat-state")).to_have_text("Waiting for permission", timeout=SECOND)
    expect(page.locator(".chat-state-note")).to_have_text("Allow or refuse it in the terminal.")
    expect(page.locator(".chat-stop")).to_be_hidden()

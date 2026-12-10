"""Reading a chat in a browser against a kernel with the fake harness: code in its
language's colours in answers and steps, a message's date beside its hour, and each chat
opening where it was left, kept by its message."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.testing import fake_harness
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Step, Takes
from tests import chat_script
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_page import at_end, choose, create, play
from tests.test_page import PAGE_FILES, SECOND

PLACES = "qoqpit.chatPlaces"
WORDS = " ".join(["the part reads well and keeps its place"] * 12)
PLAIN = "Two more:\n\n```\nplain words\n```\n\n```kotlin\nval a = 1\n```"
LONG_FUNCTIONS = 6000
COLOURS = (
    "vendor/highlight/core.js",
    "vendor/highlight/languages/python.js",
    "vendor/highlight/languages/json.js",
)
"""What the page loads to colour the scripted Python and a step's JSON."""


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def turns(count: int, words: str = "the part is fine.") -> list[Step]:
    """`count` turns of a question and an answer of `words`."""
    played: list[Step] = []
    for turn in range(count):
        played += [
            Takes(f"Question {turn}"),
            Says(f"Answer {turn}: {words}", chat_script.usage(f"t{turn}-{len(words)}")),
            Finishes(),
        ]
    return played


def events(kernel: Served, id: str) -> int:
    page = kernel.call("kernel.sessions.chat", {"id": id, "limit": 500})
    return len(page["events"])


def wait_for_events(kernel: Served, page: Page, id: str, count: int) -> None:
    for _ in range(800):
        if events(kernel, id) >= count:
            return
        page.wait_for_timeout(25)
    raise AssertionError(f"The conversation did not reach {count} events")


def top_of(page: Page, text: str) -> Any:
    """How far below the chat's top edge the message whose words are `text` begins."""
    return page.locator(".chat-list").evaluate(
        """(list, text) => {
            const node = [...list.querySelectorAll('.chat-items > .msg')]
                .find((each) => each.querySelector('.msg-body').textContent.trim() === text);
            const top = list.getBoundingClientRect().top;
            return node ? node.getBoundingClientRect().top - top : null;
        }""",
        text,
    )


def leave(page: Page, id: str, text: str, below: int) -> None:
    """Scroll so that the message `text` begins `below` pixels under the chat's top edge,
    reading older parts until it is drawn, and wait until the place is kept."""
    page.wait_for_function(
        """(text) => {
            const list = document.querySelector('.chat-list');
            const found = [...list.querySelectorAll('.chat-items > .msg .msg-body')]
                .some((body) => body.textContent.trim() === text);
            if (!found) list.scrollTop = 0;
            return found;
        }""",
        arg=text,
        polling=200,
        timeout=10 * SECOND,
    )
    page.locator(".chat-list").evaluate(
        """(list, [text, below]) => {
            const node = [...list.querySelectorAll('.chat-items > .msg')]
                .find((each) => each.querySelector('.msg-body').textContent.trim() === text);
            const top = list.getBoundingClientRect().top;
            list.scrollTop += node.getBoundingClientRect().top - top - below;
        }""",
        [text, below],
    )
    page.wait_for_timeout(100)
    assert abs(top_of(page, text) - below) <= 1
    page.wait_for_function(
        "([key, id]) => JSON.parse(localStorage.getItem(key) ?? '{}')[id]?.block !== undefined",
        arg=[PLACES, id],
    )


def expect_place(page: Page, text: str, below: int) -> None:
    page.wait_for_function(
        """([text, below]) => {
            const list = document.querySelector('.chat-list');
            const node = [...list.querySelectorAll('.chat-items > .msg')]
                .find((each) => each.querySelector('.msg-body').textContent.trim() === text);
            if (!node || !list.clientHeight) return false;
            const top = list.getBoundingClientRect().top;
            return Math.abs(node.getBoundingClientRect().top - top - below) <= 2;
        }""",
        arg=[text, below],
        timeout=10 * SECOND,
    )
    assert not at_end(page)


def kept(page: Page) -> dict[str, Any]:
    places: dict[str, Any] = page.evaluate(
        "(key) => JSON.parse(localStorage.getItem(key) ?? '{}')", PLACES
    )
    return places


def test_code_is_coloured_by_its_language_in_answers_and_steps_and_follows_the_theme(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Colours")
    play(kernel, id, *chat_script.steps()[:-1], Says(PLAIN, chat_script.usage("r3")), Finishes())
    choose(page, "Colours")

    chat = page.locator("#chat")
    code = chat.locator(".code-block pre code.language-python")
    expect(code.locator(".hljs-keyword").first).to_have_text("def")
    assert code.evaluate("(code) => code.textContent") == (
        'def login(form):\n    return check(form["user"], form["password"])\n'
    )
    plain = chat.locator(".msg.agent", has_text="Two more").locator("pre code")
    expect(plain).to_have_count(2)
    expect(plain.nth(1)).to_have_text("val a = 1")
    for each in plain.all():
        assert each.evaluate("(code) => code.children.length") == 0

    run = chat.locator("details.tool-run").first
    run.locator(":scope > .fold-line").click()
    steps = run.locator("details.tool")
    expect(steps).to_have_count(3)
    read = steps.first
    read.locator(".fold-line").click()
    expect(read.locator(".tool-input .hljs-attr")).to_have_text('"file_path"')
    expect(read.locator(".tool-result .hljs-keyword")).to_have_text("def")
    expect(read.locator(".tool-result")).to_have_text("def login(form): ...")
    ran = steps.nth(2)
    ran.locator(".fold-line").click()
    expect(ran.locator(".tool-input .hljs-string")).to_have_text('"pytest tests/test_login.py"')
    expect(ran.locator(".tool-result")).to_have_text("1 failed")
    assert ran.locator(".tool-result").evaluate("(pre) => pre.children.length") == 0

    keyword = code.locator(".hljs-keyword").first
    step_key = read.locator(".tool-input .hljs-attr")
    expect(keyword).to_have_css("color", "rgb(207, 34, 46)")
    expect(step_key).to_have_css("color", "rgb(5, 80, 174)")
    page.emulate_media(color_scheme="dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(keyword).to_have_css("color", "rgb(255, 123, 114)")
    expect(step_key).to_have_css("color", "rgb(121, 192, 255)")

    origin = kernel.address.rstrip("/")
    api = {f"{origin}/api/v1", f"ws://{origin.removeprefix('http://')}/api/v1/ws"}
    static = {f"{origin}/{name}" for name in (*PAGE_FILES, *COLOURS)}
    assert set(opened.requests) <= api | static, set(opened.requests) - api - static
    assert opened.console == []


def test_a_very_long_block_is_coloured_in_parts_without_holding_the_page_or_its_height(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    page.add_init_script(
        """
        window.longTasks = [];
        new PerformanceObserver((list) => {
            for (const task of list.getEntries()) {
                window.longTasks.push([task.startTime, task.duration]);
            }
        }).observe({ type: 'longtask' });
        new MutationObserver(() => {
            const code = document.querySelector('#chat pre code.language-python');
            if (code && window.drawnHeight === undefined) {
                window.drawnHeight = code.closest('pre').getBoundingClientRect().height;
            }
            if (code?.querySelector('.hljs-keyword') && window.colouredAt === undefined) {
                window.colouredAt = performance.now();
            }
        }).observe(document, { childList: true, subtree: true });
        """
    )
    page.reload()
    body = "".join(
        f"def part_{i}(value):  # step {i}\n    return value + {i}\n" for i in range(LONG_FUNCTIONS)
    )
    id = create(kernel, "Long code")
    play(kernel, id, Takes("Show it"), Says(f"```python\n{body}```", chat_script.usage("l")))
    choose(page, "Long code")

    code = page.locator("#chat pre code.language-python")
    page.wait_for_function(
        "(count) => document.querySelectorAll('#chat pre code .hljs-keyword').length === count",
        arg=2 * LONG_FUNCTIONS,
        timeout=30 * SECOND,
    )
    assert code.evaluate("(code) => code.textContent") == body
    after = code.evaluate("(code) => code.closest('pre').getBoundingClientRect().height")
    assert after == page.evaluate("window.drawnHeight")
    held = page.evaluate(
        """() => window.longTasks
            .filter(([start, took]) => start + took > window.colouredAt)
            .map(([, took]) => took)"""
    )
    assert max(held, default=0) < 200, held


def test_another_days_messages_show_their_date_and_the_day_once_between(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "Dated")
    earlier = datetime.now(UTC) - timedelta(days=3)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(fake_harness, "now", lambda: earlier)
        play(kernel, id, *turns(2))
        wait_for_events(kernel, page, id, 4)
    play(kernel, id, *turns(1, "today's answer."))
    choose(page, "Dated")

    times = page.locator(".chat-items .msg .msg-time")
    expect(times).to_have_count(6)
    shown = times.all_inner_texts()
    day, hour = page.evaluate(
        """(at) => [new Date(at).toLocaleDateString([], { day: 'numeric', month: 'short' }),
                    new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })]""",
        earlier.isoformat(),
    )
    assert shown[:4] == [f"{day} · {hour}"] * 4
    assert all(" · " not in text for text in shown[4:]), shown
    separators = page.locator(".chat-items > .chat-day")
    expect(separators).to_have_count(1)
    expect(separators).to_have_text("Today")
    around = separators.evaluate(
        """(day) => [day.previousElementSibling, day.nextElementSibling]
            .map((node) => node.querySelector('.msg-body').textContent.trim())"""
    )
    assert around == ["Answer 1: the part is fine.", "Question 0"]


def test_each_chat_opens_where_it_was_left_after_another_session_and_a_reload(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    long = create(kernel, "Long")
    play(kernel, long, *turns(60))
    short = create(kernel, "Short")
    play(kernel, short, *turns(2))
    wait_for_events(kernel, page, long, 120)
    choose(page, "Long")
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Answer 59: the part is fine.")
    assert at_end(page)

    leave(page, long, "Question 50", 40)
    choose(page, "Short")
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Answer 1: the part is fine.")
    assert at_end(page)
    choose(page, "Long")
    expect_place(page, "Question 50", 40)
    expect(page.locator(".chat-latest")).to_be_visible()

    page.reload()
    choose(page, "Long")
    expect_place(page, "Question 50", 40)
    assert short not in kept(page)


def test_a_kept_place_in_older_history_is_read_back_and_holds_as_history_loads_above_it(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    id = create(kernel, "History")
    play(kernel, id, *turns(250))
    wait_for_events(kernel, page, id, 500)
    choose(page, "History")
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Answer 249: the part is fine.")
    leave(page, id, "Question 51", 60)

    page.reload()
    choose(page, "History")
    expect_place(page, "Question 51", 60)
    expect(page.locator(".chat-earlier")).to_be_hidden(timeout=10 * SECOND)
    expect(page.locator(".msg.person .msg-body").first).to_have_text("Question 0")
    expect_place(page, "Question 51", 60)


def test_a_kept_place_holds_at_another_width(opened: Opened, kernel: Served) -> None:
    page = opened.page
    id = create(kernel, "Wide")
    play(kernel, id, *turns(20, WORDS))
    choose(page, "Wide")
    expect(page.locator(".msg.agent .msg-body").last).to_contain_text("Answer 19:")
    leave(page, id, "Question 12", 0)

    page.set_viewport_size({"width": 390, "height": 720})
    expect_place(page, "Question 12", 0)
    page.set_viewport_size({"width": 1280, "height": 720})
    expect_place(page, "Question 12", 0)


def test_a_chat_never_opened_or_left_at_its_end_opens_at_its_end_and_follows(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    ends = create(kernel, "Ends")
    play(kernel, ends, *turns(40))
    wait_for_events(kernel, page, ends, 80)
    create(kernel, "Other")
    choose(page, "Ends")
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Answer 39: the part is fine.")
    assert at_end(page)
    leave(page, ends, "Question 30", 0)
    page.locator(".chat-list").evaluate("(list) => { list.scrollTop = list.scrollHeight; }")
    page.wait_for_function(f"() => !JSON.parse(localStorage.getItem('{PLACES}'))['{ends}']")

    choose(page, "Other")
    expect(page.locator("#title")).to_have_text("Other")
    page.reload()
    choose(page, "Ends")
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Answer 39: the part is fine.")
    page.wait_for_function(
        "() => { const l = document.querySelector('.chat-list');"
        " return l.scrollHeight - l.scrollTop - l.clientHeight <= 2; }"
    )
    play(kernel, ends, Takes("More"), Says("Following.", chat_script.usage("f1")))
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("Following.")
    page.wait_for_function(
        "() => { const l = document.querySelector('.chat-list');"
        " return l.scrollHeight - l.scrollTop - l.clientHeight <= 2; }"
    )
    expect(page.locator(".chat-latest")).to_be_hidden()

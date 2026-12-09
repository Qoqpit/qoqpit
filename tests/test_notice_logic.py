"""The rules of this device's notifications, run as modules in a browser: which waits begin
and end as the sessions change (a question, a permission, a turn of at least five minutes
that ends), the first list only setting where each session stands, a wait told once on a
device, the words of a notification and the choice a device keeps."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules

SETUP = """
const rules = await import('/notice-rules.js');
const at = (minute) => `2026-12-09T10:${String(minute).padStart(2, '0')}:00Z`;
const session = (id, state, minute, waitingFor = null) => (
  { id, name: `Session ${id}`, state, since: at(minute), waitingFor }
);
const short = (change) => ({
  started: change.started.map((each) => `${each.id} ${each.kind}`),
  ended: change.ended.map((each) => `${each.id} ${each.kind}`),
});
const memory = () => {
  const kept = new Map();
  return { getItem: (key) => kept.get(key) ?? null, setItem: (key, value) => kept.set(key, value) };
};
"""


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    return page.evaluate(f"async () => {{ {SETUP} {body} }}")


def test_a_question_and_a_permission_begin_and_end_a_wait_and_the_first_list_tells_none(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const waits = new rules.Waits();
        const asks = session('a', 'waiting', 0, 'question');
        const allows = session('b', 'waiting', 2, 'permission');
        return [
          short(waits.observe([asks, session('b', 'idle', 0)])),
          short(waits.observe([asks, session('b', 'working', 1)])),
          short(waits.observe([asks, allows])),
          short(waits.observe([session('a', 'working', 3), allows])),
          short(waits.observe([session('a', 'waiting', 4, 'question')])),
          short(waits.observe([session('a', 'waiting', 5, 'permission')])),
        ];
        """,
    )
    assert result == [
        {"started": [], "ended": []},
        {"started": [], "ended": []},
        {"started": ["b permission"], "ended": []},
        {"started": [], "ended": ["a question"]},
        {"started": ["a question"], "ended": ["b permission"]},
        {"started": ["a permission"], "ended": ["a question"]},
    ]


def test_a_turn_of_five_minutes_that_ends_is_a_wait_until_the_agent_works_again(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const long = new rules.Waits();
        long.observe([session('a', 'idle', 0), session('b', 'idle', 0)]);
        return [
          short(long.observe([session('a', 'working', 1), session('b', 'working', 1)])),
          short(long.observe([session('a', 'waiting', 3, 'permission'), session('b', 'idle', 5)])),
          short(long.observe([session('a', 'working', 4), session('b', 'idle', 5)])),
          short(long.observe([session('a', 'idle', 6), session('b', 'idle', 5)])),
          short(long.observe([session('a', 'idle', 6), session('b', 'working', 7)])),
          short(long.observe([session('a', 'working', 8), session('b', 'idle', 9)])),
          short(long.observe([session('b', 'idle', 9)])),
        ];
        """,
    )
    assert result == [
        {"started": [], "ended": []},
        {"started": ["a permission"], "ended": []},
        {"started": [], "ended": ["a permission"]},
        {"started": ["a finished"], "ended": []},
        {"started": [], "ended": []},
        {"started": [], "ended": ["a finished"]},
        {"started": [], "ended": []},
    ]


def test_a_wait_is_told_once_on_a_device_with_only_the_name_and_its_kind(page: Page) -> None:
    result = run(
        page,
        """
        const storage = memory();
        const waits = new rules.Waits();
        waits.observe([]);
        const [wait] = waits.observe([session('a', 'waiting', 1, 'question')]).started;
        return {
          first: rules.firstTelling(storage, wait.key),
          again: rules.firstTelling(storage, wait.key),
          other: rules.firstTelling(storage, 'a:question:later'),
          words: ['question', 'permission', 'finished']
            .map((kind) => rules.noticeWords('Release notes', kind)),
        };
        """,
    )
    assert (result["first"], result["again"], result["other"]) == (True, False, True)
    assert result["words"] == [
        {"title": "Release notes", "body": "A question is waiting for you."},
        {"title": "Release notes", "body": "A permission is waiting for you."},
        {"title": "Release notes", "body": "Finished a long turn."},
    ]


def test_the_choice_is_off_until_turned_on_and_keeps_what_it_was_given(page: Page) -> None:
    result = run(
        page,
        """
        const storage = memory();
        const first = rules.readChoice(storage);
        rules.keepChoice(storage, { ...first, on: true, finished: true });
        const kept = rules.readChoice(storage);
        storage.setItem('qoqpit.notifications', '{"on": "yes", "question": false}');
        const odd = rules.readChoice(storage);
        storage.setItem('qoqpit.notifications', 'not json');
        return { first, kept, odd, broken: rules.readChoice(storage) };
        """,
    )
    off = {"on": False, "question": True, "permission": True, "finished": False}
    assert result["first"] == off
    assert result["kept"] == {**off, "on": True, "finished": True}
    assert result["odd"] == {**off, "question": False}
    assert result["broken"] == off

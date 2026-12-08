"""The walk through the person's earlier messages, run as modules in a browser: which
messages it holds, where a key leads, and the walk in the chat's box on a fake kernel."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.test_chat_logic import modules_page


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules_page(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    """Run `body` as an async function with the walk's module and the chat's support."""
    return page.evaluate(
        f"""async () => {{
            const history = await import('/message-history.js');
            const {{ settle }} = await import('/support.js');
            const {{ event, session, fakeChat }} = await import('/chat-support.js');
            const person = (id, text, fields = {{}}) =>
                event(id, {{ text, sender: {{ kind: 'person', session: null }}, ...fields }});
            const walked = async () => {{
                const t = await fakeChat();
                new history.MessageHistory(t.chat);
                const key = (code, more = {{}}) => {{
                    const pressed = new KeyboardEvent('keydown',
                        {{ code, key: code, bubbles: true, cancelable: true, ...more }});
                    t.box().dispatchEvent(pressed);
                    return pressed.defaultPrevented;
                }};
                const draft = () => JSON.parse(t.stored.get('qoqpit.drafts') ?? '{{}}').a ?? '';
                const open = (events) => t.reply(t.pending('kernel.sessions.chat').at(-1),
                    {{ events, more: false, waiting: [] }});
                return {{ ...t, key, draft, open }};
            }};
            {body}
        }}"""
    )


def test_the_history_holds_only_the_persons_own_messages_oldest_first(page: Page) -> None:
    result = run(
        page,
        """
        const other = { kind: 'session', session: 'b' };
        return history.personMessages([
            person('p1', 'First'),
            event('a1', { text: 'An answer' }),
            event('n1', { kind: 'notice', text: 'Compacted', sender: { kind: 'kernel' } }),
            event('s1', { text: 'From another session', sender: other }),
            event('t1', { kind: 'tool', text: '{}' }),
            person('p2', 'Again'),
            person('p3', 'Again'),
            person('p4', 'Not delivered', { notDeliveredReason: 'Restarted' }),
        ], [person('w1', 'Waiting')]);
        """,
    )

    assert result == ["First", "Again", "Not delivered", "Waiting"]


def test_up_walks_from_the_first_line_and_down_from_the_last_within_a_walk(page: Page) -> None:
    result = run(
        page,
        """
        const at = (value, start, end = start) => ({ value, start, end });
        const keys = [
            history.walkTo('up', at('', 0), 0),
            history.walkTo('up', at('one line', 4), 0),
            history.walkTo('up', at('first\\nsecond', 3), 2),
            history.walkTo('up', at('first\\nsecond', 8), 2),
            history.walkTo('up', at('selected', 0, 3), 0),
            history.walkTo('down', at('', 0), 0),
            history.walkTo('down', at('first\\nsecond', 8), 2),
            history.walkTo('down', at('first\\nsecond', 3), 2),
        ];
        const pressed = (fields) => history.historyKey(new KeyboardEvent('keydown', fields));
        const prevented = new KeyboardEvent('keydown', { code: 'ArrowUp', cancelable: true });
        prevented.preventDefault();
        return [keys, [
            pressed({ code: 'ArrowUp', key: 'ArrowUp' }),
            pressed({ code: 'ArrowDown', key: 'ArrowDown' }),
            pressed({ code: 'ArrowUp', altKey: true }),
            pressed({ code: 'ArrowUp', shiftKey: true }),
            pressed({ code: 'ArrowUp', isComposing: true }),
            pressed({ code: 'KeyK', key: 'ArrowUp' }),
            history.historyKey(prevented),
        ]];
        """,
    )

    assert result == [
        [1, 1, 3, None, None, None, 1, None],
        ["up", "down", None, None, None, None, None],
    ]


def test_the_walk_recalls_and_returns_to_the_draft_without_changing_it(page: Page) -> None:
    result = run(
        page,
        """
        const t = await walked();
        t.chat.show(session('a'));
        const latest = [person('p1', 'First'), event('a1'), person('p2', 'Second')];
        await t.open(latest);
        t.type('Half typed');
        const steps = [];
        const step = (code) =>
            steps.push([t.key(code), t.box().value, t.box().selectionStart, t.draft()]);
        step('ArrowUp');
        step('ArrowUp');
        step('ArrowUp');
        step('ArrowDown');
        step('ArrowDown');
        step('ArrowDown');
        return steps;
        """,
    )

    assert result == [
        [True, "Second", 0, "Half typed"],
        [True, "First", 0, "Half typed"],
        [False, "First", 0, "Half typed"],
        [True, "Second", 6, "Half typed"],
        [True, "Half typed", 10, "Half typed"],
        [False, "Half typed", 10, "Half typed"],
    ]


def test_typing_over_a_recalled_message_makes_it_the_draft_and_ends_the_walk(page: Page) -> None:
    result = run(
        page,
        """
        const t = await walked();
        t.chat.show(session('a'));
        const latest = [person('p1', 'First'), person('p2', 'Second')];
        await t.open(latest);
        t.key('ArrowUp');
        t.type('Second, changed');
        const typed = [t.key('ArrowDown'), t.box().value, t.draft()];
        t.key('ArrowUp');
        const again = t.box().value;
        t.key('ArrowDown');
        return [typed, again, t.box().value];
        """,
    )

    assert result == [[False, "Second, changed", "Second, changed"], "Second", "Second, changed"]


def test_a_key_another_part_took_and_another_session_are_left_alone(page: Page) -> None:
    result = run(
        page,
        """
        const t = await walked();
        t.chat.show(session('a'));
        await t.open([person('p1', 'For a')]);
        const list = (event) => event.preventDefault();
        t.box().addEventListener('keydown', list);
        const open = [t.key('ArrowUp'), t.box().value];
        t.box().removeEventListener('keydown', list);
        t.key('ArrowUp');
        t.chat.show(session('b'));
        await t.open([]);
        const inB = [t.box().value, t.key('ArrowDown'), t.key('ArrowUp'), t.box().value];
        return [open, inB];
        """,
    )

    assert result == [[True, ""], ["", False, False, ""]]


def test_walking_past_the_part_read_reads_older_parts_until_a_message(page: Page) -> None:
    result = run(
        page,
        """
        const t = await walked();
        t.chat.show(session('a'));
        const reads = () => t.pending('kernel.sessions.chat');
        const nothingOlder = { events: [], more: true, waiting: [] };
        await t.reply(reads()[0], { events: [event('a3')], more: true, waiting: [] });
        await t.reply(reads()[1], nothingOlder);
        const before = reads().length;
        const taken = t.key('ArrowUp');
        await settle();
        const first = reads()[before];
        await t.reply(first, { events: [event('a0')], more: true, waiting: [] });
        const second = reads()[before + 1];
        await t.reply(second, { events: [person('p0', 'Long ago')], more: false, waiting: [] });
        const found = t.box().value;
        const ends = [t.key('ArrowUp'), reads().length - before];
        return [taken, first.params.before, second.params.before, found, ends, t.draft()];
        """,
    )

    assert result == [True, "a3", "a0", "Long ago", [False, 2], ""]

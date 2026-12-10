"""The chat's view on a fake kernel, run in a browser: drafts and sending across sessions,
late answers, waiting messages, and reading older parts after a refusal."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.test_chat_logic import modules_page, run


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules_page(browser) as page:
        yield page


def test_with_storage_full_a_draft_survives_switching_and_a_failed_send(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat({ full: true });
        t.chat.show(session('a'));
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        t.type('kept for a');
        t.chat.show(session('b'));
        await t.reply(t.pending('kernel.sessions.chat')[1], EMPTY);
        t.type('to b');
        t.press('Enter');
        const sending = t.pending('kernel.sessions.send')[0];
        t.chat.show(session('a'));
        await t.reply(t.pending('kernel.sessions.chat')[2], EMPTY);
        const inA = t.box().value;
        await t.fail(sending, 'Refused', 'the agent took no message');
        const stillA = t.box().value;
        t.chat.show(session('b'));
        await t.reply(t.pending('kernel.sessions.chat')[3], EMPTY);
        return { inA, stillA, inB: t.box().value, stored: t.stored.size };
        """,
    )

    assert result == {"inA": "kept for a", "stillA": "kept for a", "inB": "to b", "stored": 0}


def test_older_parts_stop_after_a_refusal_until_asked_or_reconnected(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        const reads = () => t.pending('kernel.sessions.chat');
        const asked = (id) => event(id, { sender: { kind: 'person', session: null } });
        const latest = { events: [asked('e3'), event('e4')], more: true, waiting: [] };
        t.chat.show(session('a'));
        await t.reply(reads()[0], latest);
        const steps = [reads().map((r) => r.params.before ?? null)];
        await t.fail(reads()[1], 'Unknown event', null);
        await settle();
        const retry = t.root.querySelector('.chat-retry');
        steps.push(reads().length, retry.hidden, t.shown());
        retry.click();
        await settle();
        await t.fail(reads()[2], 'Unknown event', null);
        t.root.querySelector('.chat-list').dispatchEvent(new Event('scroll'));
        await settle();
        steps.push(reads().length);
        retry.click();
        await t.reply(reads()[3], latest);
        steps.push(reads().length, retry.hidden);
        t.kernel.socket().close();
        t.kernel.waits.at(-1).run();
        t.kernel.socket().open();
        t.kernel.socket().reply({ sequence: 1, reload: false, run: 'r' });
        await settle();
        const again = t.pending('kernel.sessions.chat').at(-1);
        await t.reply(again, { events: [asked('e1'), event('e2')], more: false, waiting: [] });
        steps.push(again.params.before, t.shown(), t.root.querySelector('.chat-earlier').hidden);
        return steps;
        """,
    )

    assert result == [
        [None, "e3"],
        2,
        False,
        ["msg person:e3", "msg agent:e4"],
        3,
        4,
        False,
        "e3",
        ["msg person:e1", "msg agent:e2", "msg person:e3", "msg agent:e4"],
        True,
    ]


def test_a_late_answer_for_another_session_is_dropped(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        t.chat.show(session('a'));
        t.chat.show(session('b'));
        const [forA, forB] = t.pending('kernel.sessions.chat');
        await t.reply(forB, { events: [event('b1', { text: 'for b' })], more: false, waiting: [] });
        await t.reply(forA, { events: [event('a1', { text: 'for a' })], more: false, waiting: [] });
        await t.change({ session: 'a', event: event('a2') });
        return t.shown();
        """,
    )

    assert result == ["msg agent:for b"]


def test_a_failed_send_goes_back_to_its_own_session_with_the_reason(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        t.chat.show(session('a'));
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        t.type('first line');
        t.press('Enter', { shiftKey: true });
        t.type('to a');
        t.press('Enter');
        const sending = t.pending('kernel.sessions.send')[0];
        const cleared = t.box().value;
        t.chat.show(session('b'));
        await t.reply(t.pending('kernel.sessions.chat')[1], EMPTY);
        t.type('to b');
        await t.fail(sending, 'Refused', 'the agent took no message');
        const inB = [t.box().value, t.root.querySelector('.chat-unsent').hidden];
        t.chat.show(session('a'));
        await t.reply(t.pending('kernel.sessions.chat')[2], EMPTY);
        const inA = [t.box().value, t.root.querySelector('.chat-unsent').textContent];
        const sends = t.pending('kernel.sessions.send').length;
        return { params: sending.params, cleared, inB, inA, sends };
        """,
    )

    assert len(result["params"].pop("operationKey")) == 32
    assert result == {
        "params": {"id": "a", "text": "to a", "answerLength": "veryShort"},
        "cleared": "",
        "inB": ["to b", True],
        "inA": ["to a", "Not sent: Refused: the agent took no message"],
        "sends": 1,
    }


def test_a_message_sent_shows_once_waiting_and_an_ended_session_takes_none(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        t.chat.show(session('a', { state: 'working' }));
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        t.box().value = 'hello';
        t.root.querySelector('.chat-compose').requestSubmit();
        const waiting = event('w', { text: 'hello', waiting: true, sender: { kind: 'person' } });
        await t.change({ session: 'a', event: waiting });
        await t.reply(t.pending('kernel.sessions.send')[0], { delivery: 'queued', event: waiting });
        const before = t.shown();
        const marked = t.root.querySelector('.msg.waiting .msg-mark').textContent;
        const taken = event('m', { text: 'hello', sender: { kind: 'person' } });
        await t.change({ session: 'a', event: taken, replaces: 'w' });
        const after = t.shown();
        t.press('Escape');
        const stop = t.pending('kernel.sessions.stop')[0].params;
        t.chat.show(session('a', { state: 'ended' }));
        const { disabled, placeholder } = t.box();
        return { before, marked, after, stop, disabled, placeholder };
        """,
    )

    assert result == {
        "before": ["msg person waiting:hello"],
        "marked": "Queued · sends when the agent is done",
        "after": ["msg person:hello"],
        "stop": {"id": "a"},
        "disabled": True,
        "placeholder": "This session has ended",
    }


def test_a_command_rejection_replaces_its_waiting_row_and_survives_reload(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        const sender = { kind: 'person' };
        const warning = 'Unknown command: /missing';
        const waiting = event('w', { text: '/missing', sender, waiting: true });
        const following = event('p', { text: 'next message', sender, waiting: true });
        const taken = event('m', { text: '/missing', sender, result: warning, error: true });
        t.chat.show(session('a'));
        const first = { ...EMPTY, waiting: [waiting, following] };
        await t.reply(t.pending('kernel.sessions.chat')[0], first);
        await t.change({ session: 'a', event: taken, replaces: waiting.id });
        const rendered = () => ({
          shown: t.shown(),
          warning: t.root.querySelector('.msg[data-id="m"] .msg-result.failed')?.textContent,
          warnings: t.root.querySelectorAll('.msg-result').length,
        });
        const beforeReload = rendered();
        t.chat.show(session('b'));
        await t.reply(t.pending('kernel.sessions.chat')[1], EMPTY);
        t.chat.show(session('a'));
        const reloaded = { ...EMPTY, events: [taken], waiting: [following] };
        await t.reply(t.pending('kernel.sessions.chat')[2], reloaded);
        return [beforeReload, rendered()];
        """,
    )

    expected = {
        "shown": ["msg person:/missing", "msg person waiting:next message"],
        "warning": "Unknown command: /missing",
        "warnings": 1,
    }
    assert result == [expected, expected]

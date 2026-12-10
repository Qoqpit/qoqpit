"""New answers read by themselves, a switch of each session's chat, run as modules in a
browser with stand-ins and a clock the test moves: off for a new session, read once the turn
is over, and never once the person turned it off, nor later when they turn it on again."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import ORIGIN
from tests.test_voice_logic import answer_voice


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    context = browser.new_context()
    context.route(f"{ORIGIN}/**", answer_voice)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"{ORIGIN}/")
    yield page
    context.close()
    assert errors == []


def run(page: Page, body: str) -> Any:
    return page.evaluate(
        f"""async () => {{
            const {{ VoiceView }} = await import('/voice-view.js');
            const {{ QUIET }} = await import('/voice-model.js');
            const support = await import('/voice-support.js');
            const store = support.standInStore();
            const kept = new Map([['qoqpit.readAloud', '["a"]']]);
            const storage = {{
                getItem: (key) => kept.get(key) ?? null,
                setItem: (key, value) => kept.set(key, value),
                removeItem: (key) => kept.delete(key),
            }};
            const speaker = support.standInSpeaker();
            const clock = support.fakeClock();
            const view = new VoiceView({{
                store, listener: support.standInListener(), speaker, send: async () => ({{}}),
                later: clock.later, cancel: clock.cancel, storage,
            }});
            const turn = (key, on) => (key === 'kernel.voice'
                ? store.set(key, on) : view.readNew.set('a', on));
            const session = {{ id: 'a', name: 'Session a', state: 'idle' }};
            let n = 0;
            const answer = (text) => view.changed({{ session: 'a', event: {{
                id: `r${{++n}}`, kind: 'message', sender: {{ kind: 'agent' }}, waiting: false, text,
            }} }});
            const read = () => speaker.utterances.map((u) => u.text);
            view.show(session, true);
            {body}
        }}"""
    )


def test_a_new_answer_is_read_once_the_turn_is_over(page: Page) -> None:
    result = run(
        page,
        """
        view.stateChanged({ ...session, state: 'working' });
        answer('Gotowe.');
        const during = read();
        view.stateChanged(session);
        const after = read();
        await clock.advance(QUIET);
        return { during, after, later: read() };
        """,
    )

    assert result == {"during": [], "after": ["Gotowe."], "later": ["Gotowe."]}


def test_new_answers_are_read_only_in_a_session_whose_switch_is_on(page: Page) -> None:
    result = run(
        page,
        """
        const other = { id: 'b', name: 'Session b', state: 'idle' };
        view.show(other, true);
        const answerOf = (text) => view.changed({ session: 'b', event: {
            id: `b${++n}`, kind: 'message', sender: { kind: 'agent' }, waiting: false, text,
        } });
        answerOf('Nowa sesja.');
        await clock.advance(QUIET);
        const fresh = read();
        view.readNew.set('b', true);
        answerOf('Teraz czytam.');
        await clock.advance(QUIET);
        const turned = read();
        view.readNew.set('a', false);
        return { fresh, turned, kept: JSON.parse(kept.get('qoqpit.readAloud')) };
        """,
    )

    assert result == {"fresh": [], "turned": ["Teraz czytam."], "kept": ["b"]}


@pytest.mark.parametrize("key", ["kernel.voice", "switch"])
def test_an_answer_waiting_to_be_read_is_dropped_when_reading_is_turned_off(
    page: Page, key: str
) -> None:
    result = run(
        page,
        f"""
        answer('Pierwsza odpowiedź.');
        await clock.advance(QUIET / 2);
        turn('{key}', false);
        await clock.advance(QUIET);
        const off = read();
        turn('{key}', true);
        await clock.advance(QUIET);
        const again = read();
        answer('Druga odpowiedź.');
        await clock.advance(QUIET);
        return {{ off, again, next: read() }};
        """,
    )

    assert result == {"off": [], "again": [], "next": ["Druga odpowiedź."]}


def test_an_answer_read_by_itself_stops_when_reading_new_answers_is_turned_off(
    page: Page,
) -> None:
    result = run(
        page,
        """
        view.stateChanged({ ...session, state: 'working' });
        answer('Długa odpowiedź.');
        view.stateChanged(session);
        const reading = view.reader.key;
        view.readNew.set('a', false);
        return { reading, stopped: speaker.current.stopped, key: view.reader.key };
        """,
    )

    assert result == {"reading": "r1", "stopped": True, "key": None}

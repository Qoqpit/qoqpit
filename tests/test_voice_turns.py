"""The conversation's ways of listening and its spoken commands, run as modules in a browser
with a stand-in for the speech recognition and a clock the test moves: Manual turns opened
and sent by a tap, the pause of Auto as set, each command in Polish and English, a command
inside a longer sentence, and the tones of the turns."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import ORIGIN
from tests.test_voice_logic import answer_voice, run

SEND = ["Koniec przekazu", "Over."]
ADD = ["Dodaj jeszcze.", "add more"]
STOP = ["Zatrzymaj przetwarzanie!", "Stop processing"]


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


def test_manual_listens_only_for_a_turn_the_person_opens_and_sends_it_at_the_next_tap(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const t = talking({ mode: 'manual' });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        const ready = [t.talk.phase, t.listener.starts.length, talkLine(t.talk).keys];
        t.talk.turn();
        const opened = [t.talk.phase, t.listener.starts.length, talkLine(t.talk).keys];
        t.listener.phrase('Opisz eksport,');
        await t.clock.advance(PAUSE * 5);
        t.listener.end(null);
        await t.clock.advance(1000);
        t.listener.phrase('dla strony wydania.');
        t.listener.phrase('Koniec przekazu');
        const waiting = [t.sends.length, t.listener.starts.length, talkLine(t.talk).step];
        const handle = t.listener.current;
        t.talk.turn();
        await settle();
        const sent = [t.talk.phase, handle.stopped, t.sends.map((s) => s.text)];
        t.taken(1, 'Opisz eksport, dla strony wydania.');
        t.state('working');
        t.answered(1, 'Gotowe.');
        t.state('idle');
        t.speaker.finish();
        await t.clock.advance(PAUSE);
        const after = [t.talk.phase, t.listener.starts.length];
        t.talk.turn();
        t.talk.turn();
        return { ready, opened, waiting, sent, after, empty: [t.talk.phase, t.sends.length],
                 tones: t.tones };
        """,
    )

    assert result["ready"] == ["ready", 0, "Manual · Space starts your turn · Esc ends"]
    assert result["opened"] == ["listening", 1, "Manual · Space sends your turn · Esc ends"]
    assert result["waiting"] == [
        0,
        2,
        "Heard: “Opisz eksport, dla strony wydania.”",
    ]
    assert result["sent"] == ["answering", True, ["Opisz eksport, dla strony wydania."]]
    assert result["after"] == ["ready", 2]
    assert result["empty"] == ["ready", 1]
    assert result["tones"] == ["listen", "sent", "answer", "listen"]


def test_a_command_said_in_manual_is_neither_acted_on_nor_sent(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ mode: 'manual' });
        t.talk.start({ id: 'a', name: 'Session a', state: 'working' });
        t.talk.turn();
        t.listener.phrase('Zatrzymaj przetwarzanie');
        const line = talkLine(t.talk).step;
        t.talk.turn();
        await settle();
        return { line, sends: t.sends.length, stops: t.stops, phase: t.talk.phase };
        """,
    )

    assert result == {
        "line": "Heard “Zatrzymaj przetwarzanie” · commands act in Auto; not sent",
        "sends": 0,
        "stops": [],
        "phase": "ready",
    }


def test_the_pause_of_auto_is_the_one_set_and_a_change_applies_from_the_next_turn(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const t = talking({ pause: 1 });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pierwsza');
        const keys = talkLine(t.talk).keys;
        t.settings.pause = 3;
        await t.clock.advance(999);
        const early = t.sends.length;
        await t.clock.advance(1);
        const first = t.sends.length;
        t.listener.phrase('Druga');
        await t.clock.advance(2999);
        const second = t.sends.length;
        await t.clock.advance(1);
        return { keys, early, first, second, last: t.sends.length,
                 texts: t.sends.map((s) => s.text) };
        """,
    )

    assert result == {
        "keys": "Auto · say “Koniec przekazu” or pause 1 s · Esc ends",
        "early": 0,
        "first": 1,
        "second": 1,
        "last": 2,
        "texts": ["Pierwsza", "Druga"],
    }


@pytest.mark.parametrize("said", SEND)
def test_the_command_to_send_sends_the_turn_at_once_without_its_words(
    page: Page, said: str
) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase(arg);
        const alone = [talkLine(t.talk).step, t.sends.length];
        t.listener.phrase('Opisz eksport dla strony wydania.');
        t.listener.phrase(arg);
        const line = talkLine(t.talk).step;
        await settle();
        await t.clock.advance(PAUSE * 3);
        return { alone, line, sends: t.sends.map((s) => s.text) };
        """,
        said,
    )

    assert result["alone"] == [f"Heard “{said}” · nothing to send", 0]
    assert result["line"] == f"Heard “{said}” · sending your turn"
    assert result["sends"] == ["Opisz eksport dla strony wydania."]


@pytest.mark.parametrize("said", ADD)
def test_the_command_to_add_queues_what_follows_while_the_agent_works(
    page: Page, said: str
) -> None:
    result = run(
        page,
        """
        const t = talking({ send: async (id, text, _instruction, sends) => {
            sends.push(text);
            return { delivery: sends.length > 1 ? 'queued' : 'delivered',
                     event: { id: `sent-${sends.length}` } };
        } });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Popraw testy.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Popraw testy.');
        t.state('working');
        t.listener.phrase(arg);
        const line = [talkLine(t.talk).step, t.sends.length];
        await t.clock.advance(PAUSE * 2);
        t.listener.phrase('I uruchom je jeszcze raz.');
        await t.clock.advance(PAUSE);
        await settle();
        return { line, sends: t.sends, after: talkLine(t.talk).step, stops: t.stops };
        """,
        said,
    )

    assert result["line"] == [f"Heard “{said}” · what you say next joins the queue", 1]
    assert result["sends"] == ["Popraw testy.", "I uruchom je jeszcze raz."]
    assert result["after"] == "Sent; queued until the agent is free"
    assert result["stops"] == []


@pytest.mark.parametrize("said", STOP)
def test_the_command_to_stop_stops_the_agent_at_once_and_what_follows_is_the_new_message(
    page: Page, said: str
) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Przepisz cały moduł.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Przepisz cały moduł.');
        t.state('working');
        t.listener.phrase(arg);
        const at = [t.stops.slice(), t.talk.phase, talkLine(t.talk).step];
        t.answered(1, 'Przerwana odpowiedź.');
        t.state('idle');
        t.listener.phrase('Zmień tylko nazwę funkcji.');
        await t.clock.advance(PAUSE);
        await settle();
        return { at, sends: t.sends.map((s) => s.text), read: t.speaker.utterances.length };
        """,
        said,
    )

    assert result["at"] == [
        ["a"],
        "listening",
        f"Heard “{said}” · stopping the agent; what you say next is the new message",
    ]
    assert result["sends"] == ["Przepisz cały moduł.", "Zmień tylko nazwę funkcji."]
    assert result["read"] == 0


@pytest.mark.parametrize("said", ["Dodaj jeszcze", "Stop processing"])
def test_a_command_while_the_agent_is_idle_does_nothing_and_says_so(page: Page, said: str) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase(arg);
        await t.clock.advance(PAUSE * 2);
        return { line: talkLine(t.talk).step, sends: t.sends.length, stops: t.stops };
        """,
        said,
    )

    did = {
        "Dodaj jeszcze": "the agent is not working; what you say next is sent",
        "Stop processing": "the agent is not working; nothing to stop",
    }[said]
    assert result == {"line": f"Heard “{said}” · {did}", "sends": 0, "stops": []}


@pytest.mark.parametrize(
    "sentence",
    [
        "Napisz, że koniec przekazu jest o piątej.",
        "Over the weekend the build broke.",
        "Dodaj jeszcze jeden test.",
        "Please stop processing the old logs.",
    ],
)
def test_a_command_inside_a_longer_sentence_is_sent_as_words(page: Page, sentence: str) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'working' });
        t.listener.phrase(arg);
        const early = t.sends.length;
        await t.clock.advance(PAUSE);
        return { early, sends: t.sends.map((s) => s.text), stops: t.stops };
        """,
        sentence,
    )

    assert result == {"early": 0, "sends": [sentence], "stops": []}


def test_auto_marks_listening_the_turn_sent_and_the_answer_with_tones(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        const started = t.tones.slice();
        t.listener.phrase('Pytanie');
        await t.clock.advance(PAUSE);
        const sent = t.tones.slice();
        t.taken(1, 'Pytanie');
        t.state('working');
        t.answered(1, 'Odpowiedź.');
        t.state('idle');
        const answer = t.tones.slice();
        t.speaker.finish();
        return { started, sent, answer, again: t.tones };
        """,
    )

    assert result == {
        "started": ["listen"],
        "sent": ["listen", "sent"],
        "answer": ["listen", "sent", "answer"],
        "again": ["listen", "sent", "answer", "listen"],
    }

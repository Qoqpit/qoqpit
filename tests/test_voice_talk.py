"""The conversation mode's steps, run as modules in a browser with stand-ins for listening
and speaking and a clock the test moves: hands-free turns, interrupting, what arrives late
for a session no longer talked to, and changes that come before the kernel's answer."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import ORIGIN
from tests.test_voice_logic import answer_voice, run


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


def test_three_turns_run_hands_free_with_each_message_sent_once_as_said(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        const steps = [];
        const said = ['Co się zmieniło?', 'A testy przechodzą?', 'Dziękuję, to wszystko.'];
        for (const [n, words] of said.entries()) {
            t.listener.partial(words.slice(0, 5));
            t.listener.phrase(words);
            await t.clock.advance(PAUSE - 1);
            const early = t.sends.length;
            await t.clock.advance(1);
            t.taken(n + 1, words);
            t.state('working');
            t.answered(n + 1, `Krótka odpowiedź numer ${n + 1}.`);
            const beforeIdle = t.talk.phase;
            t.state('idle');
            steps.push([early, beforeIdle, t.talk.phase, t.speaker.current.text]);
            t.speaker.finish();
            steps.push(t.talk.phase);
        }
        const line = talkView(t.talk);
        return { steps, sends: t.sends, listening: t.listener.starts.length, line };
        """,
    )

    assert result["sends"] == [
        {"id": "a", "text": "Co się zmieniło?", "instruction": "Be brief."},
        {"id": "a", "text": "A testy przechodzą?", "instruction": "Be brief."},
        {"id": "a", "text": "Dziękuję, to wszystko.", "instruction": "Be brief."},
    ]
    assert result["steps"] == [
        [0, "answering", "speaking", "Krótka odpowiedź numer 1."],
        "listening",
        [1, "answering", "speaking", "Krótka odpowiedź numer 2."],
        "listening",
        [2, "answering", "speaking", "Krótka odpowiedź numer 3."],
        "listening",
    ]
    assert result["listening"] == 1
    assert result["line"] == {
        "name": "Session a",
        "phase": "listening",
        "status": "Listening…",
        "said": "",
        "press": "Pause listening",
        "muted": False,
        "state": "Listening",
        "error": None,
        "keys": "Tap or Space pauses · Esc ends",
    }


def test_speaking_over_an_answer_stops_it_but_its_own_echo_does_not(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ instruction: '  ' });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie');
        t.state('working');
        t.answered(1, 'The build is green and the tests pass.');
        t.state('idle');
        t.listener.partial('the build is');
        const afterEcho = [t.talk.phase, t.speaker.current.stopped];
        t.listener.partial('stop');
        const afterSpeech = [t.talk.phase, t.speaker.current.stopped, t.talk.heard];
        return { afterEcho, afterSpeech, instruction: t.sends[0].instruction };
        """,
    )

    assert result["afterEcho"] == ["speaking", False]
    assert result["afterSpeech"] == ["listening", True, "stop"]
    assert result["instruction"] is None


def test_a_key_pressed_stops_the_reading_and_listening_goes_on(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie');
        t.answered(1, 'Odpowiedź.');
        await t.clock.advance(QUIET);
        const speaking = t.talk.phase;
        t.talk.hush();
        return { speaking, after: t.talk.phase, stopped: t.speaker.current.stopped,
                 listening: !t.listener.current.stopped };
        """,
    )

    assert result == {
        "speaking": "speaking",
        "after": "listening",
        "stopped": True,
        "listening": True,
    }


def test_nothing_heard_or_read_late_reaches_a_session_no_longer_talked_to(page: Page) -> None:
    result = run(
        page,
        """
        let release;
        const t = talking({ send: (id, text, _instruction, sends) => new Promise((resolve) => {
            sends.push({ id, text });
            release = () => resolve({ delivery: 'queued', event: { id: 'sent-1' } });
        }) });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        const first = t.listener.current;
        t.listener.phrase('Dla sesji a');
        await t.clock.advance(PAUSE);
        t.talk.leave();
        release();
        await settle();
        const afterLeave = t.talk.phase;
        t.listener.phrase('spóźnione słowa', first);
        t.listener.end(null, first);
        await t.clock.advance(PAUSE * 3);
        t.talk.start({ id: 'b', name: 'Session b', state: 'idle' });
        t.listener.phrase('spóźnione znowu', first);
        await t.clock.advance(PAUSE * 3);
        return { sends: t.sends, afterLeave, stopped: first.stopped, heardInB: t.talk.heard,
                 starts: t.listener.starts.length };
        """,
    )

    assert result["sends"] == [{"id": "a", "text": "Dla sesji a"}]
    assert result["afterLeave"] == "off"
    assert result["stopped"] is True
    assert result["heardInB"] == ""
    assert result["starts"] == 2


def test_a_reading_that_ends_after_leaving_does_not_start_listening(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie');
        t.state('working');
        t.answered(1, 'Odpowiedź.');
        t.state('idle');
        const utterance = t.speaker.current;
        t.talk.leave();
        utterance.onEnd();
        await t.clock.advance(PAUSE);
        const starts = t.listener.starts.length;
        return { phase: t.talk.phase, stopped: utterance.stopped, starts };
        """,
    )

    assert result == {"phase": "off", "stopped": True, "starts": 1}


def test_listening_starts_again_after_silence_and_stops_on_a_failure(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.partial('niedokończone');
        t.listener.end('no-speech');
        await t.clock.advance(1000);
        const restarted = t.listener.starts.length;
        await t.clock.advance(PAUSE);
        const sent = t.sends.map((s) => s.text);
        t.listener.end('not-allowed');
        await t.clock.advance(1000);
        const starts = t.listener.starts.length;
        return { restarted, sent, phase: t.talk.phase, error: t.talk.error, starts };
        """,
    )

    assert result == {
        "restarted": 2,
        "sent": ["niedokończone"],
        "phase": "off",
        "error": "The microphone is not allowed for this page.",
        "starts": 2,
    }


def test_a_refused_message_is_said_and_the_mode_listens_on(page: Page) -> None:
    result = run(
        page,
        """
        const refused = Object.assign(new Error('Refused'), {
            reason: "the session's agent is not running" });
        const t = talking({ send: async () => { throw refused; } });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Halo');
        await t.clock.advance(PAUSE);
        await settle();
        const line = talkView(t.talk);
        t.state('ended');
        return { line, phase: t.talk.phase, error: t.talk.error };
        """,
    )

    assert result["line"]["error"] == "Not sent: the session's agent is not running"
    assert result["line"]["status"] == "Listening…"
    assert (result["phase"], result["error"]) == ("off", "The session has ended.")


def test_an_answer_that_comes_before_the_kernel_says_what_was_sent_is_read_once(
    page: Page,
) -> None:
    result = run(
        page,
        """
        let release;
        const t = talking({ send: (id, text, _instruction, sends) => new Promise((resolve) => {
            sends.push(text);
            release = () => resolve({ delivery: 'delivered', event: { id: 'sent-1' } });
        }) });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie');
        t.state('working');
        t.answered(1, 'Odpowiedź przed potwierdzeniem.');
        t.state('idle');
        const before = [t.talk.phase, t.speaker.utterances.length];
        release();
        await settle();
        const read = t.speaker.utterances.map((u) => u.text);
        t.speaker.finish();
        t.state('working');
        t.state('idle');
        await t.clock.advance(QUIET);
        return { before, read, after: t.talk.phase, count: t.speaker.utterances.length };
        """,
    )

    assert result == {
        "before": ["sending", 0],
        "read": ["Odpowiedź przed potwierdzeniem."],
        "after": "listening",
        "count": 1,
    }


def test_two_sends_in_flight_each_bind_their_own_message_and_the_newer_answer_is_read(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const releases = [];
        const t = talking({ send: (id, text, _instruction, sends) => new Promise((resolve) => {
            sends.push(text);
            const n = sends.length;
            releases.push(() => resolve({ delivery: 'queued', event: { id: `sent-${n}` } }));
        }) });
        t.talk.start({ id: 'a', name: 'Session a', state: 'working' });
        t.listener.phrase('Pierwsze');
        await t.clock.advance(PAUSE);
        t.listener.phrase('Drugie');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pierwsze');
        t.answered(1, 'Odpowiedź na pierwsze.');
        releases[1]();
        await settle();
        const afterSecond = [t.talk.phase, t.speaker.utterances.length];
        releases[0]();
        await settle();
        const afterFirst = [t.talk.phase, t.speaker.utterances.length];
        t.taken(2, 'Drugie');
        t.state('working');
        t.answered(2, 'Odpowiedź na drugie.');
        t.state('idle');
        return { sends: t.sends, afterSecond, afterFirst,
                 read: t.speaker.utterances.map((u) => u.text), line: talkView(t.talk) };
        """,
    )

    assert result["sends"] == ["Pierwsze", "Drugie"]
    assert result["afterSecond"] == ["answering", 0]
    assert result["afterFirst"] == ["answering", 0]
    assert result["read"] == ["Odpowiedź na drugie."]
    line = result["line"]
    assert (line["phase"], line["said"]) == ("speaking", "“Odpowiedź na drugie.”")
    assert result["line"]["status"] == "Speaking. Speak or press a key to stop"


def test_muting_stops_listening_and_drops_what_was_heard_while_the_answer_is_still_read(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        const views = [];
        t.listener.phrase('Pytanie');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie');
        t.state('working');
        views.push(talkView(t.talk).phase);
        const ear = t.listener.current;
        t.listener.partial('niewysłane');
        t.talk.mute();
        t.listener.phrase('po wyciszeniu', ear);
        t.listener.end(null, ear);
        await t.clock.advance(PAUSE * 3);
        t.answered(1, 'Odpowiedź.');
        t.state('idle');
        views.push(talkView(t.talk).phase);
        t.speaker.finish();
        const muted = talkView(t.talk);
        t.talk.press();
        const unmuted = [talkView(t.talk).phase, t.talk.muted, ear.stopped];
        return { views, muted, unmuted, sends: t.sends.map((s) => s.text),
                 read: t.speaker.utterances.map((u) => u.text), starts: t.listener.starts.length };
        """,
    )

    assert result["views"] == ["thinking", "speaking"]
    assert result["muted"] == {
        "name": "Session a",
        "phase": "ready",
        "status": "Muted. Press the ball to talk",
        "said": "",
        "press": "Talk",
        "muted": True,
        "state": "Muted",
        "error": None,
        "keys": "Tap or Space talks · Esc ends",
    }
    assert result["unmuted"] == ["listening", False, True]
    assert result["sends"] == ["Pytanie"]
    assert result["read"] == ["Odpowiedź."]
    assert result["starts"] == 2


def test_a_press_on_the_orb_sends_what_was_heard_at_once_and_stops_a_reading(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking();
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Wyślij od razu');
        const heard = talkView(t.talk);
        t.talk.press();
        await settle();
        const sent = [t.sends.map((s) => s.text), talkView(t.talk).phase];
        await t.clock.advance(PAUSE * 2);
        t.taken(1, 'Wyślij od razu');
        const waiting = talkView(t.talk).press;
        t.talk.press();
        t.state('working');
        t.answered(1, 'Gotowe.');
        t.state('idle');
        t.talk.press();
        return { heard: [heard.said, heard.press, heard.phase], sent, waiting,
                 after: t.talk.phase, stopped: t.speaker.current.stopped,
                 count: t.sends.length };
        """,
    )

    assert result == {
        "heard": ["“Wyślij od razu”", "Send now", "hearing"],
        "sent": [["Wyślij od razu"], "thinking"],
        "waiting": None,
        "after": "listening",
        "stopped": True,
        "count": 1,
    }

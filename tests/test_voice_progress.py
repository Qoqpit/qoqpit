"""Progress said while the agent works, run as modules in a browser with stand-ins for
listening and speaking and a clock the test moves: the acknowledgement at the first step,
the interval set in the settings, that it still works when nothing new came and at most
every second interval, a compaction said once, the person's voice stopping a line and the
microphone's echo of it never becoming their words, and the setting that turns progress off
while the answer is read either way."""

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


def test_the_first_step_is_acknowledged_then_new_words_and_at_most_every_second_quiet_interval(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        const texts = () => t.speaker.utterances.map((u) => u.text);
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Sprawdź wydruk.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Sprawdź wydruk.');
        t.state('working');
        t.tool(1);
        const ack = texts();
        t.speaker.finish();
        t.answered(1, 'Sprawdzam wydrukowaną tabelę.');
        t.tool(2);
        await t.clock.advance(1000);
        const update = texts();
        t.speaker.finish();
        await t.clock.advance(1000);
        const quiet = texts();
        await t.clock.advance(1000);
        const still = texts();
        return { ack, update, quiet, still, phase: t.talk.phase };
        """,
    )

    assert result["ack"] == ["Dobrze, już sprawdzam."]
    assert result["update"] == ["Dobrze, już sprawdzam.", "Sprawdzam wydrukowaną tabelę."]
    assert result["quiet"] == result["update"]
    assert result["still"] == [
        "Dobrze, już sprawdzam.",
        "Sprawdzam wydrukowaną tabelę.",
        "Nadal nad tym pracuję.",
    ]
    assert result["phase"] == "answering"


def test_a_line_the_agent_wrote_again_is_not_repeated_and_still_comes_at_the_second_interval(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        const texts = () => t.speaker.utterances.map((u) => u.text);
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Sprawdź wydruk.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Sprawdź wydruk.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.answered(2, 'Sprawdzam tabelę.');
        t.tool(2);
        await t.clock.advance(1000);
        t.speaker.finish();
        t.answered(3, 'Sprawdzam tabelę.');
        t.tool(3);
        await t.clock.advance(1000);
        const repeated = texts();
        await t.clock.advance(1000);
        return { repeated, still: texts() };
        """,
    )

    assert result["repeated"] == ["Dobrze, już sprawdzam.", "Sprawdzam tabelę."]
    assert result["still"] == [
        "Dobrze, już sprawdzam.",
        "Sprawdzam tabelę.",
        "Nadal nad tym pracuję.",
    ]


def test_a_compaction_is_said_when_it_starts_and_once(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        const texts = () => t.speaker.utterances.map((u) => u.text);
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Sprawdź wydruk.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Sprawdź wydruk.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.state('working', { compacting: { since: 'c1' } });
        const first = texts();
        t.speaker.finish();
        t.state('working', { compacting: { since: 'c1' } });
        const again = texts();
        t.state('working', { compacting: { since: 'c2' } });
        const second = texts();
        return { first, again, second };
        """,
    )

    compaction = "Chwileczkę, skracam historię rozmowy. Odpowiem, gdy będzie gotowa."
    again = "Jeszcze chwila, porządkuję rozmowę. Zaraz odpowiem."
    assert result["first"] == ["Dobrze, już sprawdzam.", compaction]
    assert result["again"] == result["first"]
    assert result["second"] == ["Dobrze, już sprawdzam.", compaction, again]


def test_the_persons_voice_stops_the_line_and_the_microphones_echo_is_never_their_words(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Sprawdź wydruk.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Sprawdź wydruk.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.answered(1, 'Sprawdzam tabelę.');
        t.tool(2);
        await t.clock.advance(1000);
        const line = t.speaker.current.text;
        t.listener.partial('Sprawdzam');
        const echo = [t.talk.heard, t.speaker.current.stopped];
        t.listener.partial('Poczekaj, dodaj test.');
        const stopped = t.speaker.current.stopped;
        t.listener.phrase('Poczekaj, dodaj test.');
        await t.clock.advance(PAUSE);
        return { line, echo, stopped, sends: t.sends.map((s) => s.text),
                 phase: t.talk.phase };
        """,
    )

    assert result["line"] == "Sprawdzam tabelę."
    assert result["echo"] == ["", False]
    assert result["stopped"] is True
    assert result["sends"] == ["Sprawdź wydruk.", "Poczekaj, dodaj test."]
    assert result["phase"] == "answering"


def test_a_late_echo_of_a_line_is_dropped_too(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Sprawdź wydruk.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Sprawdź wydruk.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.answered(1, 'Sprawdzam tabelę.');
        t.tool(2);
        await t.clock.advance(1000);
        t.speaker.finish();
        t.listener.phrase('Sprawdzam tabelę.');
        await t.clock.advance(PAUSE);
        const early = t.sends.length;
        await t.clock.advance(2000);
        t.listener.phrase('Dodaj jeszcze jeden test.');
        await t.clock.advance(PAUSE);
        return { early, sends: t.sends.map((s) => s.text) };
        """,
    )

    assert result["early"] == 1
    assert result["sends"] == ["Sprawdź wydruk.", "Dodaj jeszcze jeden test."]


def test_the_setting_turns_progress_off_and_the_answer_is_read_either_way(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progress: false });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Sprawdź wydruk.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Sprawdź wydruk.');
        t.state('working');
        t.tool(1);
        const working = t.speaker.utterances.map((u) => u.text);
        await t.clock.advance(5000);
        const quiet = t.speaker.utterances.map((u) => u.text);
        t.answered(1, 'Gotowe.');
        t.state('idle');
        return { working, quiet, read: t.speaker.utterances.map((u) => u.text) };
        """,
    )

    assert result["working"] == []
    assert result["quiet"] == []
    assert result["read"] == ["Gotowe."]


def test_a_progress_line_skips_code_and_addresses_and_is_short(page: Page) -> None:
    result = run(
        page,
        """
        return {
            code: voice.progressLine('```js\\nconst x = 1;\\n```\\n\\nSprawdzam tabelę.', 'pl'),
            inline: voice.progressLine('Uruchamiam `uv run pytest` teraz.', 'pl'),
            address: voice.progressLine('Sprawdzam https://example.com/x i tabelę.', 'pl'),
            long: voice.progressLine('a '.repeat(200), 'en'),
        };
        """,
    )

    assert result["code"] == "Sprawdzam tabelę."
    assert result["inline"] == "Uruchamiam teraz."
    assert result["address"] == "Sprawdzam i tabelę."
    assert result["long"].endswith("…")
    assert len(result["long"]) <= 141
    assert "https://" not in result["address"]


def test_an_early_tool_before_the_send_resolves_is_acknowledged_after_the_phase_moves(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        const texts = t.speaker.utterances.map((u) => u.text);
        return { texts, phase: t.talk.phase };
        """,
    )

    assert result["texts"] == ["Dobrze, już sprawdzam."]
    assert result["phase"] == "answering"


def test_waiting_before_an_answer_then_working_goes_on_with_progress(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        const texts = () => t.speaker.utterances.map((u) => u.text);
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.state('waiting');
        t.state('working');
        t.answered(1, 'Jeszcze sprawdzam tabelę.');
        t.tool(2);
        await t.clock.advance(1000);
        return { texts: texts(), phase: t.talk.phase };
        """,
    )

    assert result["texts"] == ["Dobrze, już sprawdzam.", "Jeszcze sprawdzam tabelę."]
    assert result["phase"] == "answering"


@pytest.mark.parametrize("state", ["waiting", "idle"])
def test_an_answer_said_whole_as_progress_ends_the_turn_without_being_read_again(
    page: Page, state: str
) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        const texts = () => t.speaker.utterances.map((u) => u.text);
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.answered(1, 'Sprawdzam wydrukowaną tabelę.');
        t.tool(2);
        await t.clock.advance(1000);
        t.speaker.finish();
        t.state(arg);
        await t.clock.advance(QUIET);
        return { texts: texts(), phase: t.talk.phase, pending: t.talk.pending };
        """,
        state,
    )

    assert result["texts"] == ["Dobrze, już sprawdzam.", "Sprawdzam wydrukowaną tabelę."]
    assert result["phase"] == "listening"
    assert result["pending"] is None


def test_an_answer_the_agent_wrote_before_it_waits_is_read(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        const texts = () => t.speaker.utterances.map((u) => u.text);
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.answered(1, 'Czy mogę usunąć stary plik?');
        t.state('waiting');
        return { texts: texts(), phase: t.talk.phase };
        """,
    )

    assert result["texts"] == ["Dobrze, już sprawdzam.", "Czy mogę usunąć stary plik?"]
    assert result["phase"] == "speaking"


def test_an_answer_during_a_progress_line_does_not_repeat(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.answered(1, 'Przejrzałem plik config.');
        t.tool(2);
        t.answered(2, 'Gotowe. Wszystko działa.');
        t.state('idle');
        t.speaker.finish();
        await t.clock.advance(QUIET);
        t.speaker.finish();
        const allTexts = t.speaker.utterances.map((u) => u.text);
        const answerRead = allTexts.filter((t) => t.includes('Gotowe'));
        return { answerRead, all: allTexts };
        """,
    )

    assert result["answerRead"] == ["Gotowe. Wszystko działa."]


def test_a_text_only_turn_is_acknowledged_when_the_agent_writes_again(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        const texts = () => t.speaker.utterances.map((u) => u.text);
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie.');
        t.state('working');
        t.answered(1, 'Już sprawdzam i zaraz odpowiem.');
        const first = texts();
        t.answered(2, 'Przeglądam jeszcze tabelę wyników.');
        return { first, texts: texts(), phase: t.talk.phase };
        """,
    )

    assert result["first"] == []
    assert result["texts"] == ["Dobrze, już sprawdzam."]
    assert result["phase"] == "answering"


def test_progress_in_english(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1, language: 'en-US' });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('What changed?');
        await t.clock.advance(PAUSE);
        t.taken(1, 'What changed?');
        t.state('working');
        t.tool(1);
        const ack = t.speaker.utterances.map((u) => u.text);
        t.speaker.finish();
        t.answered(1, 'Looking at the changelog.');
        t.tool(2);
        await t.clock.advance(1000);
        const update = t.speaker.utterances.map((u) => u.text);
        return { ack, update, language: t.talk.progress.language };
        """,
    )

    assert result["ack"] == ["Okay, let me check that."]
    assert result["update"] == ["Okay, let me check that.", "Looking at the changelog."]
    assert result["language"] == "en"


def test_turning_progress_off_during_a_turn_stops_it(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.settings.progress = false;
        t.talk.endProgress();
        await t.clock.advance(2000);
        t.answered(1, 'Gotowe.');
        t.state('idle');
        return { texts: t.speaker.utterances.map((u) => u.text),
                 active: t.talk.progress.active };
        """,
    )

    assert result["texts"] == ["Dobrze, już sprawdzam.", "Gotowe."]
    assert result["active"] is False


def test_no_pending_timer_after_leave(page: Page) -> None:
    result = run(
        page,
        """
        const t = talking({ progressEvery: 1 });
        t.talk.start({ id: 'a', name: 'Session a', state: 'idle' });
        t.listener.phrase('Pytanie.');
        await t.clock.advance(PAUSE);
        t.taken(1, 'Pytanie.');
        t.state('working');
        t.tool(1);
        t.speaker.finish();
        t.talk.leave();
        return { pending: t.clock.pending, active: t.talk.progress.active };
        """,
    )

    assert result["pending"] == 0
    assert result["active"] is False


def test_progress_line_drops_file_paths_and_version_numbers(page: Page) -> None:
    result = run(
        page,
        """
        return {
            path: voice.progressLine(
                'Sprawdzam src/qoqpit/page/voice-model.js pod kątem błędów.', 'pl'),
            ext: voice.progressLine('Editing voice-talk.js to fix a bug.', 'en'),
            version: voice.progressLine('Version 2.1.337 has the fix for this.', 'en'),
            slash: voice.progressLine('tests/test_voice_progress.py is the new test.', 'en'),
            sentenceAfterExt: voice.progressLine(
                'W pliku src/qoqpit/page/voice.js jest błąd. Trzeba go poprawić.', 'pl'),
            abbr: voice.progressLine(
                'I changed line 5. Next I will add a test.', 'en'),
        };
        """,
    )

    assert result["path"] == "Sprawdzam pod kątem błędów."
    assert result["ext"] == "Editing to fix a bug."
    assert result["version"] == "Version 2.1.337 has the fix for this."
    assert result["slash"] == "is the new test."
    assert result["sentenceAfterExt"] == "Trzeba go poprawić."
    assert result["abbr"] == "Next I will add a test."

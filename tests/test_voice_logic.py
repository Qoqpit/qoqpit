"""The voice's logic, run as modules in a browser with stand-ins for listening and speaking:
the spoken text made from an answer, the language and voice it is read with, each engine's
woman's and man's voice and what was kept before, dictation, and where the sound goes."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route

from tests.page_modules import ORIGIN, answer

VOICE_SUPPORT = Path(__file__).with_name("voice_support.js")
ANSWER = """Here is what changed in **the tests**.

- One test was *renamed*.
- See [the guide](https://example.com/guide) or https://example.com/raw.

```python
def test_it():
    assert True
```

| Test | Result |
|------|--------|
| a    | passed |

Run `uv run pytest` → done."""


def answer_voice(route: Route) -> None:
    if route.request.url == f"{ORIGIN}/voice-support.js":
        route.fulfill(path=VOICE_SUPPORT, content_type="text/javascript")
    else:
        answer(route)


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


def run(page: Page, body: str, arg: Any = None) -> Any:
    return page.evaluate(
        f"""async (arg) => {{
            const voice = await import('/voice-model.js');
            const browser = await import('/voice.js');
            const support = await import('/voice-support.js');
            const {{ standInListener, standInSpeaker, settle, talking, VOICES }} = support;
            const {{ PAUSE }} = await import('/voice-talk.js');
            const {{ talkView }} = await import('/voice-talk-view.js');
            const {{ Reader, QUIET }} = voice;
            {body}
        }}""",
        arg,
    )


def test_an_answer_is_spoken_as_text_with_code_and_tables_named_and_links_by_their_text(
    page: Page,
) -> None:
    spoken = run(page, "return voice.spokenText(arg);", ANSWER)

    assert spoken == (
        "Here is what changed in the tests. One test was renamed. See the guide or a link."
        " A code block. A table. Run uv run pytest, done."
    )
    assert run(
        page, "return voice.spokenText(arg);", "The build passed.\n\n| Wynik |\n|---|\n| żółw |"
    ) == ("The build passed. A table.")


def test_a_polish_answer_names_what_it_skips_in_polish(page: Page) -> None:
    spoken = run(
        page,
        "return voice.spokenText(arg);",
        "## Wynik\n\nTesty przeszły, ale jest jedna uwaga:\n\n```\nlog\n```\n\n| a |\n|---|\n| 1 |",
    )

    assert spoken == "Wynik. Testy przeszły, ale jest jedna uwaga: Blok kodu. Tabela."


def test_the_language_of_a_text_and_the_voice_that_reads_it(page: Page) -> None:
    result = run(
        page,
        """
        const pick = (language, chosen = {}) =>
            voice.chooseVoice(VOICES, language, chosen)?.name ?? null;
        return {
            polish: voice.languageOf('Czy to się da zrobić?'),
            polishVerb: voice.languageOf('To jest gotowe.'),
            polishInitialVerb: voice.languageOf('Jest gotowe.'),
            english: voice.languageOf('Is this done?'),
            englishName: voice.languageOf('Jest is installed.', 'pl-PL'),
            other: voice.languageOf('Hallo Welt', 'de-DE'),
            pl: pick('pl'), en: pick('en-GB'), chosen: pick('pl-PL', { pl: 'pl-2' }),
            gone: pick('pl', { pl: 'gone' }), none: pick('de'),
        };
        """,
    )

    assert result == {
        "polish": "pl",
        "polishVerb": "pl",
        "polishInitialVerb": "pl",
        "english": "en",
        "englishName": "en",
        "other": "de",
        "pl": "Zosia",
        "en": "Samantha",
        "chosen": "Krzysztof",
        "gone": "Zosia",
        "none": None,
    }


def test_a_polish_answer_is_read_by_a_polish_voice_and_an_english_one_by_an_english_voice(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const speaker = standInSpeaker();
        const options = () => ({ rate: 1.5, chosen: {}, fallback: 'en' });
        const reader = new Reader({ speaker, options });
        reader.read('Wszystkie testy przeszły.');
        speaker.finish();
        reader.read(arg);
        const english = speaker.utterances.slice(1).map((u) => u.voice.name);
        return { polish: speaker.utterances[0], english, rate: speaker.current.rate };
        """,
        ANSWER,
    )

    assert result["polish"]["voice"]["name"] == "Zosia"
    assert result["polish"]["language"] == "pl-PL"
    assert result["polish"]["text"] == "Wszystkie testy przeszły."
    assert set(result["english"]) == {"Samantha"}
    assert result["rate"] == 1.5


def test_a_long_answer_is_read_in_pieces_and_a_reading_stops_at_once(page: Page) -> None:
    result = run(
        page,
        """
        const speaker = standInSpeaker();
        const options = () => ({ rate: 1, chosen: {}, fallback: 'en' });
        const reader = new Reader({ speaker, options });
        const ends = [];
        const sentence = (n) => `This is sentence number ${n} of the answer.`;
        const long = Array.from({ length: 12 }, (_, n) => sentence(n)).join(' ');
        reader.read(long, { key: 'e1', onEnd: (done) => ends.push(done) });
        const first = { key: reader.key, count: speaker.utterances.length };
        speaker.current.onEnd();
        reader.stop();
        const pieces = voice.pieces('word '.repeat(90));
        return { first, stopped: speaker.current.stopped, key: reader.key, ends,
                 sizes: voice.pieces(long).map((p) => p.length <= 200),
                 longest: Math.max(...pieces.map((p) => p.length)) };
        """,
    )

    assert result["first"] == {"key": "e1", "count": 1}
    assert result["stopped"] is True
    assert result["key"] is None
    assert result["ends"] == [False]
    assert all(result["sizes"])
    assert result["longest"] <= 200


def test_the_reader_keeps_a_decimal_and_a_version_whole_at_utterance_boundaries(page: Page) -> None:
    decimal_lead = "word " * 39 + "is"
    version_lead = "word " * 38 + "Version"
    spoken = run(
        page,
        """
        const speaker = standInSpeaker();
        const options = () => ({ rate: 1, chosen: {}, fallback: 'en' });
        const reader = new Reader({ speaker, options });
        reader.read(arg);
        speaker.finish();
        return speaker.utterances.map((utterance) => utterance.text);
        """,
        f"{decimal_lead} 0.05 percent. {version_lead} 2.1.337 is installed.",
    )

    assert spoken == [decimal_lead, "0.05 percent.", version_lead, "2.1.337 is installed."]


def test_dictated_words_follow_what_the_box_held(page: Page) -> None:
    result = run(
        page,
        """
        return [
            voice.dictated('', ['Dzień dobry'], ''),
            voice.dictated('Napisz test.', ['Potem'], 'uruchom go'),
            voice.dictated('Held ', [], ''),
        ];
        """,
    )

    assert result == ["Dzień dobry", "Napisz test. Potem uruchom go", "Held "]


def test_where_the_sound_goes_and_why_the_microphone_is_absent(page: Page) -> None:
    result = run(
        page,
        """
        const ua = {
            chrome: 'Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/142.0 Safari/537.36',
            edge: 'Mozilla/5.0 (Windows NT 10.0) Chrome/142.0 Safari/537.36 Edg/142.0',
            safari: 'Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Version/26.0 Safari/605.1.15',
            firefox: 'Mozilla/5.0 (X11; Linux x86_64; rv:146.0) Gecko/20100101 Firefox/146.0',
        };
        const makers = Object.fromEntries(
            Object.entries(ua).map(([name, agent]) => [name, voice.makerOf(agent)]));
        const note = (fields) => voice.listeningNote({ available: true, reason: null, ...fields });
        const Recognition = function () {};
        return {
            makers,
            google: note({ maker: 'Google' }),
            edge: note({ maker: 'Microsoft' }),
            apple: note({ maker: 'Apple' }),
            unknown: note({ maker: null }),
            none: note({ available: false, reason: browser.listeningAbsence({}) }),
            insecure: browser.listeningAbsence({
                webkitSpeechRecognition: Recognition, isSecureContext: false }),
            offered: browser.listeningAbsence({
                SpeechRecognition: Recognition, isSecureContext: true }),
        };
        """,
    )

    assert result["makers"] == {
        "chrome": "Google",
        "edge": "Microsoft",
        "safari": "Apple",
        "firefox": "Mozilla",
    }
    assert result["google"] == (
        "This browser sends the sound of your voice to Google's speech service to recognise it,"
        " so listening needs the internet."
    )
    assert "to Microsoft's speech service" in result["edge"]
    assert result["apple"].startswith(
        "This browser may send the sound of your voice to Apple's speech service"
    )
    assert "may send the sound of your voice to its maker's speech service" in result["unknown"]
    assert result["none"] == (
        "The microphone is not offered: this browser has no built-in listening."
        " Reading aloud still works."
    )
    assert "HTTPS" in result["insecure"]
    assert result["offered"] is None


def test_an_online_voice_is_named_without_guessing_whose_service_reads_it(page: Page) -> None:
    result = run(
        page,
        """
        const picks = await import('/voice-picks.js');
        return {
            online: voice.voiceNote(VOICES[0]),
            local: voice.voiceNote(VOICES[1]),
            choices: picks.sideChoices(VOICES, 'en', 'woman', { en: 'en-online' })
                .map((c) => [c.label, c.chosen]),
        };
        """,
    )

    assert result["online"] == "Online English (online: the text goes to a speech service)"
    assert result["local"] == "Samantha (this device)"
    assert result["choices"] == [
        ["Automatic: Samantha (this device)", False],
        ["Online English (online: the text goes to a speech service)", True],
        ["Samantha (this device)", False],
    ]


def test_each_engine_keeps_its_woman_s_and_man_s_voice_and_one_of_that_gender_comes_first(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const picks = await import('/voice-picks.js');
        const cloud = [
            { id: 'v-1', name: 'Adam', language: 'pl', gender: 'man', service: 'ElevenLabs' },
            { id: 'v-2', name: 'Ola', language: 'pl', gender: 'woman', service: 'ElevenLabs' },
        ];
        let kept = picks.allPicks('{}', '{}');
        kept = picks.allPicks(picks.keepPick(kept, 'elevenlabs', 'man', 'pl-PL', 'v-2'), '{}');
        const browser = picks.keepPick(kept, 'browser', 'woman', 'pl-PL', 'pl-1');
        kept = picks.allPicks(picks.keepPick(kept, 'local', 'woman', 'pl-PL', 'dorota'), browser);
        const automatic = picks.keepPick(kept, 'elevenlabs', 'man', 'pl', '');
        const named = (list, side, chosen) =>
            picks.sideChoices(list, 'pl-PL', side, chosen)[0].label;
        return {
            kept,
            browser: JSON.parse(browser),
            automatic: JSON.parse(automatic),
            woman: voice.chooseVoice(cloud, 'pl', {}, 'woman').name,
            man: voice.chooseVoice(cloud, 'pl', {}, 'man').name,
            chosen: voice.chooseVoice(cloud, 'pl', { pl: 'v-1' }, 'woman').name,
            unknown: voice.chooseVoice(VOICES, 'pl', {}, 'man').name,
            listed: [named(cloud, 'woman', {}), named(cloud, 'man', {})],
            sides: ['', 'woman', 'child'].map(picks.sideOf),
            keys: ['browser', 'elevenlabs'].map(picks.picksKey),
        };
        """,
    )

    assert result["kept"] == {
        "elevenlabs": {"man": {"pl": "v-2"}},
        "local": {"woman": {"pl": "dorota"}},
        "browser": {"woman": {"pl": "pl-1"}},
    }
    assert result["browser"] == {"browser": {"woman": {"pl": "pl-1"}}}
    assert result["automatic"] == {
        "elevenlabs": {"man": {}},
        "local": {"woman": {"pl": "dorota"}},
    }
    assert (result["woman"], result["man"], result["chosen"]) == ("Ola", "Adam", "Adam")
    assert result["unknown"] == "Zosia"
    assert result["listed"] == ["Automatic: Ola (ElevenLabs)", "Automatic: Adam (ElevenLabs)"]
    assert result["sides"] == ["man", "woman", "man"]
    assert result["keys"] == ["kernel.voiceBrowserPicks", "kernel.voicePicks"]


def test_the_reader_reads_in_the_voice_of_the_side_the_conversation_speaks_with(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const view = await import('/voice-view.js');
        const values = {
            'kernel.voiceSide': 'woman',
            'kernel.voiceBrowserPicks': JSON.stringify(
                { browser: { woman: { pl: 'pl-1' }, man: { pl: 'pl-2' } } }),
        };
        let side = 'woman';
        const get = (key) => (key === 'kernel.voiceSide' ? { value: side }
            : key in values ? { value: values[key] } : undefined);
        const speaker = standInSpeaker();
        const options = () => ({ ...view.voiceOptions(get, 'pl-PL'), fallback: 'pl' });
        const reader = new Reader({ speaker, options });
        const said = 'Wszystkie testy przeszły.';
        reader.read(said);
        speaker.finish();
        side = 'man';
        reader.read(said);
        speaker.finish();
        reader.read(said, { side: 'woman' });
        return speaker.utterances.map((u) => u.voice.name);
        """,
    )

    assert result == ["Zosia", "Krzysztof", "Zosia"]


def test_what_was_kept_before_is_carried_over_once_to_both_voices_and_every_device(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const picks = await import('/voice-picks.js');
        const former = {
            'kernel.voiceListener': { value: 'groq', isSet: true },
            'kernel.voices': {
                value: JSON.stringify({ pl: 'pl-1', 'elevenlabs:pl': 'v-ola' }),
                isSet: true,
            },
        };
        const chosen = { ...former, 'kernel.voiceWriter': { value: 'deepinfra', isSet: true } };
        return {
            former: picks.carriedOver((key) => former[key]),
            chosen: picks.carriedOver((key) => chosen[key]).writes.map(([key]) => key),
            none: picks.carriedOver(() => undefined),
        };
        """,
    )

    assert result["former"] == {
        "writes": [
            ["kernel.voiceWriter", "groq"],
            ["kernel.voiceBrowserPicks", '{"browser":{"woman":{"pl":"pl-1"},"man":{"pl":"pl-1"}}}'],
            ["kernel.voicePicks", '{"elevenlabs":{"woman":{"pl":"v-ola"},"man":{"pl":"v-ola"}}}'],
        ],
        "resets": ["kernel.voiceListener", "kernel.voices"],
    }
    assert result["chosen"] == ["kernel.voiceBrowserPicks", "kernel.voicePicks"]
    assert result["none"] == {"writes": [], "resets": []}


def test_the_listening_language_is_a_choice_and_spoken_answers_are_always_asked_brief(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const settings = await import('/voice-settings.js');
        const view = await import('/voice-view.js');
        const listed = (chosen) => settings.listeningChoices('pl-PL', chosen)
            .map((c) => [c.id, c.label, c.chosen]);
        const values = (brief) => (key) => key === 'kernel.voiceBriefAnswers'
            ? { value: brief } : undefined;
        return {
            browser: listed('').slice(0, 3),
            other: listed('fi-FI').at(-1),
            count: listed('en-US').length,
            on: view.voiceOptions(values(true), 'pl-PL', 'browser', '[Spoken.]').instruction,
            off: view.voiceOptions(values(false), 'pl-PL', 'browser', '[Spoken.]').instruction,
            unread: view.voiceOptions(() => undefined, 'pl-PL', 'browser', '[Spoken.]').instruction,
        };
        """,
    )

    assert result["browser"] == [
        ["", "Browser's language (Polish)", True],
        ["pl-PL", "Polish (Poland)", False],
        ["en-US", "American English", False],
    ]
    assert result["other"] == ["fi-FI", "Finnish (Finland)", True]
    assert result["count"] == 16
    assert (result["on"], result["off"], result["unread"]) == ("[Spoken.]",) * 3

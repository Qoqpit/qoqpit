"""The voice engines' logic, run as modules in a browser with stand-ins for the services, the
microphone and the player: the parts a service reads in, what a service wrote down cleaned,
listening cut at pauses into WAV pieces, the chosen engine and its fallback when it is
missing a key, refused, or otherwise failed, and the engine's speaker and listener."""

from typing import Any

from playwright.sync_api import Browser, Page

from tests.page_modules import modules

STAND_INS = """
const values = {};
const said = [];
const events = [];
const store = { get: (k) => (k in values ? { value: values[k] } : null), onChange: () => {},
    write: async (k, v) => { values[k] = v; return { key: k, value: v }; } };
class FakeAudio {
    play() {
        const src = this.src;
        if (!src.startsWith('data:')) events.push('play');
        setTimeout(() => { if (this.src === src && !src.startsWith('data:')) {
            events.push('ended'); this.onended?.(); } }, 20);
        return Promise.resolve();
    }
    pause() { this.src = 'data:paused'; }
}
const scope = { Audio: FakeAudio, navigator: { mediaDevices: { getUserMedia: () => {} } },
    AudioContext: class {}, isSecureContext: true };
const browserSpeaker = { available: true, spoken: [], voices: () => [], onVoices: () => {},
    utter(text, options) {
        browserSpeaker.spoken.push(text);
        setTimeout(() => options.onEnd(null), 5);
        return { stop: () => {} };
    } };
const browserListener = { available: true, reason: null, starts: [],
    start(options) { browserListener.starts.push(options); return { stop: () => {} }; } };
const settle = (ms = 0) => new Promise((resolve) => setTimeout(resolve, ms));
const block = (level, length = 4800) =>
    Float32Array.from({ length }, (_, i) => level * Math.sin(i / 3));
const made = (clock = undefined) => new engines.VoiceEngines(
    { store, notify: (t) => said.push(t), ...(clock ? { clock } : {}) });
"""


def run(page: Page, body: str) -> Any:
    return page.evaluate(
        f"""async () => {{
            const engines = await import('/voice-engines.js');
            const cloud = await import('/voice-cloud.js');
            const capture = await import('/voice-capture.js');
            const words = await import('/voice-words.js');
            const model = await import('/voice-model.js');
            {STAND_INS}
            {body}
        }}"""
    )


def test_a_service_reads_in_the_cockpits_part_sizes(browser: Browser) -> None:
    with modules(browser) as page:
        parts = run(
            page,
            """
            const sentence = (n) => `Sentence number ${n} says a little more about the change.`;
            const text = Array.from({ length: 30 }, (_, n) => sentence(n + 1)).join(' ');
            return { short: cloud.serviceParts(text, true).map((p) => p.length),
                long: cloud.serviceParts(text, false).map((p) => p.length) };
            """,
        )

    first = len("Sentence number 1 says a little more about the change.")
    assert parts["short"][0] == first
    assert parts["short"][1] < 250 < parts["short"][1] + first + 3
    assert all(size <= 600 for size in parts["short"][2:])
    assert max(parts["short"][2:]) > 250
    assert parts["long"][0] <= 300
    assert all(size <= 2000 for size in parts["long"])
    assert len(parts["long"]) == 2


def test_what_a_service_wrote_down_is_cleaned_of_captions_and_loops(browser: Browser) -> None:
    with modules(browser) as page:
        cleaned = run(
            page,
            """
            return [
                'Napraw test logowania. Dziękuję za uwagę.',
                'Thanks for watching!',
                'Dziękuję.',
                'Zrób to. [music] Teraz.',
                'Tak. Tak. Tak. Tak.',
                'Sprawdź build. Popraw test. Dobrze. Dobrze. Dobrze.',
                'Subtitles by the Amara.org community',
            ].map(words.spokenWords);
            """,
        )

    assert cleaned == [
        "Napraw test logowania.",
        "",
        "",
        "Zrób to. Teraz.",
        "",
        "Sprawdź build. Popraw test.",
        "",
    ]


def test_listening_is_cut_at_pauses_into_wav_pieces_of_16_khz(browser: Browser) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const pieces = new capture.Pieces();
            const got = [];
            const feed = (level, seconds) => { for (let t = 0; t < seconds; t += 0.1) {
                const piece = pieces.feed(block(level), 0.1); if (piece) got.push(piece); } };
            feed(0, 1); feed(0.3, 1.5); feed(0, 1);
            feed(0.3, 0.1); feed(0, 1);
            feed(0.3, 0.6);
            const rest = pieces.end();
            const wav = capture.wavOf(got[0], 48000);
            const header = new DataView(await wav.arrayBuffer());
            return { count: got.length, blocks: got[0].length, rest: rest?.length ?? 0,
                type: wav.type,
                rate: header.getUint32(24, true), bytes: wav.size,
                riff: String.fromCharCode(...new Uint8Array(await wav.slice(0, 4).arrayBuffer())) };
            """,
        )

    assert result["count"] == 1
    assert 20 <= result["blocks"] <= 30
    assert result["rest"] > 0
    assert (result["riff"], result["type"], result["rate"]) == ("RIFF", "audio/wav", 16000)
    assert result["bytes"] == 44 + result["blocks"] * 1600 * 2


def test_a_missing_engine_or_failed_one_falls_back_to_the_browser(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            let now = 0;
            const voice = made(() => now);
            // Add extra engines as plugins would, with state for ones missing a key.
            voice.extra = [
                { id: 'elevenlabs', name: 'ElevenLabs', speaks: true, listens: true,
                  state: 'ElevenLabs needs an API key.', voices: [] },
                { id: 'deepinfra', name: 'DeepInfra', speaks: true, listens: true,
                  state: 'DeepInfra needs an API key.', voices: [] },
                { id: 'groq', name: 'Groq (Whisper)', speaks: false, listens: true,
                  state: 'Groq needs an API key.', voices: [] },
            ];
            values['kernel.voiceSpeaker'] = 'elevenlabs';
            values['kernel.voiceListener'] = 'groq';
            // Chosen engines without a key are not usable: browser takes over.
            const missing = [voice.effective('speaking'), voice.effective('listening')];
            // fellBack says why once per reason.
            voice.fellBack('speaking'); voice.fellBack('speaking'); voice.fellBack('listening');
            // Mark elevenlabs as ready (no state) — now it is usable.
            voice.extra.find((e) => e.id === 'elevenlabs').state = null;
            const nowKeyed = [voice.effective('speaking'), voice.effective('listening')];
            // Refused key stays down until cleared; non-refused failure rests 30s.
            voice.failed('elevenlabs',
                { message: 'ElevenLabs refused the API key', refused: true });
            voice.failed('groq', { message: 'Groq answered 503' });
            const failed = [voice.effective('speaking'), voice.effective('listening')];
            now = 31000;
            // groq's failure rested, but its state still says it needs a key.
            const rested = [voice.effective('speaking'), voice.effective('listening')];
            // Clear groq's state too — now it is usable again.
            voice.extra.find((e) => e.id === 'groq').state = null;
            const afterClear = voice.effective('listening');
            // After key change: clear the refused failure.
            voice.failures.delete('elevenlabs');
            const again = voice.effective('speaking');
            const listed = voice.engines('listening').map((e) => e.id);
            return { missing, nowKeyed, failed, rested, afterClear, again, said, listed,
                speakers: voice.engines('speaking').map((e) => e.id) };
            """,
        )

    assert result["missing"] == ["browser", "browser"]
    assert result["nowKeyed"] == ["elevenlabs", "browser"]
    assert result["failed"] == ["browser", "browser"]
    assert result["rested"] == ["browser", "browser"]
    assert result["afterClear"] == "groq"
    assert result["again"] == "elevenlabs"
    assert result["said"] == [
        "ElevenLabs needs an API key.",
        "Groq needs an API key.",
        "ElevenLabs refused the API key. The browser's own voice takes over for now.",
        "Groq answered 503. The browser's own voice takes over for now.",
    ]
    assert result["speakers"] == ["browser", "elevenlabs", "deepinfra"]
    assert result["listed"] == ["browser", "elevenlabs", "deepinfra", "groq"]


def test_the_engine_speaker_plays_recordings_and_falls_back_when_refused(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            let speeches = [];
            let shouldRefuse = false;
            const voice = made();
            // Add an engine plugin as PluginEngines would: id, voices, speech method.
            voice.extra = [
                { id: 'elevenlabs', name: 'ElevenLabs', key: null, speaks: true, listens: true,
                  state: null, voices: [
                    { id: 'george', name: 'George (male)', language: 'pl' },
                    { id: 'sarah', name: 'Sarah (female)', language: 'pl' },
                    { id: 'ola', name: 'Ola (female)', language: 'pl' },
                  ],
                  async speech(part, { language, voice, signal }) {
                    speeches.push({ part, language, voice });
                    if (shouldRefuse) throw { message: 'invalid key', refused: true };
                    return new Blob(['mp3'], { type: 'audio/mpeg' });
                  },
                },
            ];
            values['kernel.voiceSpeaker'] = 'elevenlabs';
            const speaker = new engines.EngineSpeaker(
                { engines: voice, browser: browserSpeaker, scope });
            await settle(10);
            const offered = speaker.voices().filter((v) => v.language === 'pl').map((v) => v.name);
            const options = () => ({ rate: 1.25, chosen: { en: 'ola' }, fallback: 'en' });
            const reader = new model.Reader({ speaker, options });
            const sentence = (n) => `This is sentence ${n + 1} of the answer that is read.`;
            const text = Array.from({ length: 12 }, (_, n) => sentence(n)).join(' ');
            let done = null;
            reader.read(text, { onEnd: (finished) => { done = finished; } });
            while (done === null) await settle(20);
            const first = { done, speeches: speeches.map((s) => s.part),
                languages: speeches.map((s) => s.language) };
            speeches = [];
            shouldRefuse = true; done = null;
            reader.read('Krótka odpowiedź. Druga część.',
                { onEnd: (finished) => { done = finished; } });
            while (done === null) await settle(20);
            return { offered, first, done, browser: browserSpeaker.spoken, said,
                after: speaker.engine };
            """,
        )

    first = result["first"]
    assert result["offered"] == ["George (male)", "Sarah (female)", "Ola (female)"]
    assert first["done"] is True
    assert len(first["speeches"]) >= 2
    assert all(lang == "en" for lang in first["languages"])
    assert result["done"] is True
    assert "Krótka odpowiedź. Druga część." in result["browser"]
    assert result["said"] == ["invalid key. The browser's own voice takes over for now."]
    assert result["after"] == "browser"


def test_the_engine_listener_writes_down_each_phrase_and_falls_back_on_failure(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const voice = made();
            let transcripts = [];
            let shouldRefuse = false;
            // Add an engine as a plugin would.
            voice.extra = [
                { id: 'groq', name: 'Groq (Whisper)', key: null, speaks: false, listens: true,
                  state: null, voices: [],
                  async transcript(audio, language) {
                    transcripts.push(language);
                    if (shouldRefuse) throw { message: 'invalid key', refused: true };
                    return `Words ${transcripts.length}.`;
                  },
                },
            ];
            values['kernel.voiceListener'] = 'groq';
            let feed = null;
            const open = async (_scope, onBlock) => {
                feed = onBlock;
                return { rate: 48000, stop: () => { feed = null; } };
            };
            const listener = new engines.EngineListener(
                { engines: voice, browser: browserListener, scope, open });
            const heard = [];
            const options = { language: 'pl-PL', onPartial: () => {},
                onPhrase: (t) => heard.push(t), onEnd: (e) => heard.push(`end ${e}`) };
            const say = (level, seconds) => {
                for (let t = 0; t < seconds; t += 0.1) feed?.(block(level), 48000);
            };
            const handle = listener.start(options);
            await settle();
            say(0, 0.5); say(0.3, 1); say(0, 1);
            await settle(20);
            say(0.3, 0.8);
            await handle.finish();
            const first = { heard: heard.slice(), langs: transcripts.slice() };
            transcripts = [];
            shouldRefuse = true;
            const again = listener.start(options);
            await settle();
            say(0.3, 0.6); say(0, 1);
            await settle(20);
            return { first, falls: browserListener.starts.length, said,
                finish: typeof again.finish };
            """,
        )

    first = result["first"]
    assert first["heard"] == ["Words 1.", "Words 2."]
    assert first["langs"] == ["pl", "pl"]
    assert result["falls"] == 1
    assert result["finish"] == "undefined"
    assert result["said"] == ["invalid key. The browser's own voice takes over for now."]

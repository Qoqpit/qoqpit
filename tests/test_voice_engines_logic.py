"""The voice engines' logic, run as modules in a browser with stand-ins for the services, the
microphone and the player: the parts a service reads in, what a service wrote down cleaned,
listening cut at pauses into WAV pieces, a key kept on the device only with the browser
taking over while it is missing or refused, and the engine's speaker and listener."""

from typing import Any

from playwright.sync_api import Browser, Page

from tests.page_modules import modules

STAND_INS = """
const kept = new Map();
const storage = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, String(v)),
    removeItem: (k) => kept.delete(k) };
const values = {};
const writes = [];
const store = { get: (k) => (k in values ? { value: values[k] } : null), onChange: () => {},
    write: async (k, v) => { writes.push([k, v]); values[k] = v; return { key: k, value: v }; } };
const said = [];
const events = [];
const asked = [];
let refuse = false;
const fetcher = async (address, init = {}) => {
    asked.push({ address, init, body: init.body });
    events.push(`fetch ${asked.length}`);
    if (refuse) return new Response(JSON.stringify({ detail: { message: 'invalid key' } }),
        { status: 401, headers: { 'content-type': 'application/json' } });
    if (address.endsWith('/voices')) return Response.json({ voices: [
        { voice_id: 'v-ola', name: 'Ola', labels: { gender: 'female' } }] });
    if (address.includes('transcriptions') || address.includes('speech-to-text'))
        return Response.json({ text: `Words ${asked.length}.` });
    return new Response(new Blob(['mp3'], { type: 'audio/mpeg' }));
};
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
    { store, storage, fetcher, notify: (t) => said.push(t), ...(clock ? { clock } : {}) });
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


def test_a_key_stays_on_the_device_and_a_missing_or_refused_one_falls_back(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            let now = 0;
            const voice = made(() => now);
            values['kernel.voiceSpeaker'] = 'elevenlabs';
            values['kernel.voiceListener'] = 'groq';
            const missing = [voice.effective('speaking'), voice.effective('listening')];
            voice.fellBack('speaking'); voice.fellBack('speaking'); voice.fellBack('listening');
            voice.setKey('elevenlabs', '  sk_test  ');
            voice.setKey('groq', 'gsk_test');
            const keyed = [voice.effective('speaking'), voice.effective('listening'),
                kept.get('qoqpit.voiceKey.elevenlabs')];
            const refused = new cloud.ServiceError(
                'ElevenLabs refused the API key', { refused: true });
            voice.failed('elevenlabs', refused);
            voice.failed('groq', new cloud.ServiceError('Groq answered 503'));
            const failed = [voice.effective('speaking'), voice.effective('listening')];
            now = 31000;
            const rested = [voice.effective('speaking'), voice.effective('listening')];
            voice.setKey('elevenlabs', 'sk_new');
            const listed = voice.engines('listening').map((e) => e.id);
            return { missing, keyed, failed, rested, again: voice.effective('speaking'), said,
                writes, listed,
                speakers: voice.engines('speaking').map((e) => e.id) };
            """,
        )

    assert result["missing"] == ["browser", "browser"]
    assert result["keyed"] == ["elevenlabs", "groq", "sk_test"]
    assert result["failed"] == ["browser", "browser"]
    assert result["rested"] == ["browser", "groq"]
    assert result["again"] == "elevenlabs"
    assert result["writes"] == []
    assert result["said"] == [
        (
            "No ElevenLabs key on this device: speaking with the browser's voice."
            " Add it in Settings → Voice."
        ),
        "No Groq key on this device: listening with the browser. Add it in Settings → Voice.",
        "ElevenLabs refused the API key. The browser's own voice takes over for now.",
        "Groq answered 503. The browser's own voice takes over for now.",
    ]
    assert result["speakers"] == ["browser", "elevenlabs", "deepinfra"]
    assert result["listed"] == ["browser", "elevenlabs", "deepinfra", "groq"]


def test_the_engine_speaker_asks_for_the_next_part_while_one_plays_and_falls_back_when_refused(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const voice = made();
            values['kernel.voiceSpeaker'] = 'elevenlabs';
            voice.setKey('elevenlabs', 'sk_test');
            const speaker = new engines.EngineSpeaker(
                { engines: voice, browser: browserSpeaker, scope });
            speaker.voices();
            await settle(10);
            const offered = speaker.voices().filter((v) => v.language === 'pl').map((v) => v.name);
            const options = () => ({ rate: 1.25, chosen: { en: 'v-ola' }, fallback: 'en' });
            const reader = new model.Reader({ speaker, options });
            const sentence = (n) => `This is sentence ${n + 1} of the answer that is read.`;
            const text = Array.from({ length: 12 }, (_, n) => sentence(n)).join(' ');
            let done = null;
            reader.read(text, { onEnd: (finished) => { done = finished; } });
            while (done === null) await settle(10);
            const spoken = asked.filter((a) => a.address.includes('text-to-speech'));
            const first = { events: events.slice(), done,
                bodies: spoken.map((a) => JSON.parse(a.body)),
                address: spoken[0].address, key: spoken[0].init.headers['xi-api-key'] };
            refuse = true; done = null;
            const onEnd = (finished) => { done = finished; };
            reader.read('Krótka odpowiedź. Druga część.', { onEnd });
            while (done === null) await settle(10);
            return { offered, first, done, browser: browserSpeaker.spoken, said,
                after: speaker.engine };
            """,
        )

    first = result["first"]
    assert result["offered"] == ["George (male)", "Sarah (female)", "Ola (female)"]
    assert first["done"] is True
    assert len(first["bodies"]) == 2
    assert first["events"].index("fetch 3") < first["events"].index("ended")
    assert first["bodies"][0]["model_id"] == "eleven_flash_v2_5"
    assert first["bodies"][0]["language_code"] == "en"
    assert "/text-to-speech/v-ola?" in first["address"]
    assert first["key"] == "sk_test"
    assert result["done"] is True
    assert result["browser"] == ["Krótka odpowiedź. Druga część."]
    assert result["said"] == [
        "ElevenLabs refused the API key: invalid key. The browser's own voice takes over for now."
    ]
    assert result["after"] == "browser"


def test_the_engine_listener_writes_down_each_phrase_and_finishes_with_the_last_words(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const voice = made();
            values['kernel.voiceListener'] = 'groq';
            voice.setKey('groq', 'gsk_test');
            let feed = null;
            const open = async (_scope, onBlock) => {
                feed = onBlock;
                return { rate: 48000, stop: () => { feed = null; } };
            };
            const listener = new engines.EngineListener(
                { engines: voice, browser: browserListener, scope, open });
            const heard = [], busy = [];
            const options = { language: 'pl-PL', onPartial: () => {},
                onPhrase: (t) => heard.push(t), onEnd: (e) => heard.push(`end ${e}`),
                onBusy: (b) => busy.push(b), onStart: () => heard.push('open') };
            const say = (level, seconds) => {
                for (let t = 0; t < seconds; t += 0.1) feed?.(block(level), 48000);
            };
            const handle = listener.start(options);
            await settle();
            say(0, 0.5); say(0.3, 1); say(0, 1);
            await settle(20);
            say(0.3, 0.8);
            await handle.finish();
            const form = asked[0].body;
            const first = { heard: heard.slice(), busy: busy.slice(), model: form.get('model'),
                language: form.get('language'), file: form.get('file').type,
                auth: asked[0].init.headers.Authorization };
            refuse = true;
            const again = listener.start(options);
            await settle();
            say(0.3, 0.6); say(0, 1);
            await settle(20);
            return { first, falls: browserListener.starts.length, said,
                finish: typeof again.finish };
            """,
        )

    first = result["first"]
    assert first["heard"] == ["open", "Words 1.", "Words 2."]
    assert first["busy"][0] is True
    assert first["busy"][-1] is False
    assert (first["model"], first["language"], first["file"]) == (
        "whisper-large-v3",
        "pl",
        "audio/wav",
    )
    assert first["auth"] == "Bearer gsk_test"
    assert result["falls"] == 1
    assert result["finish"] == "undefined"
    assert result["said"] == [
        "Groq refused the API key: invalid key. The browser's own voice takes over for now."
    ]

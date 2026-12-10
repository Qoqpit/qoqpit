// The woman's and the man's voice of each engine that reads aloud, which knows nothing of the
// page: what is kept, by engine, side and language (`kernel.voicePicks` for every engine but
// the browser, `kernel.voiceBrowserPicks` for the browser's own voices, which are this
// device's), the side the conversation speaks with (`kernel.voiceSide`), what Settings →
// Voice lists for a side, and the carry-over, once, of what was kept before each engine had
// two voices: this device's engine that wrote down (`kernel.voiceListener`) and its voice
// for each language (`kernel.voices`).

import { base, chooseVoice, readVoices, voiceNote } from './voice-model.js';

export const SIDES = ['woman', 'man'];
export const SIDE = 'kernel.voiceSide';
export const PICKS = 'kernel.voicePicks';
export const BROWSER_PICKS = 'kernel.voiceBrowserPicks';
const WRITER = 'kernel.voiceWriter';
const FORMER_WRITER = 'kernel.voiceListener';
const FORMER_VOICES = 'kernel.voices';
const BROWSER = 'browser';
// The side spoken with until the person chooses one, as the kernel's default.
const FIRST_SIDE = 'man';

export const sideOf = (value) => (SIDES.includes(value) ? value : FIRST_SIDE);

// The setting that keeps the voices chosen for `engine`.
export const picksKey = (engine) => (engine === BROWSER ? BROWSER_PICKS : PICKS);

// The voices chosen, by engine, side and language, from the value of either setting;
// nothing for a value that is not an object.
export function readPicks(text) {
  const picks = readVoices(text);
  return Object.fromEntries(Object.entries(picks).filter(([, sides]) => sides !== null && typeof sides === 'object'));
}

// Every engine's voices chosen: the shared ones and this device's for the browser.
export function allPicks(shared, device) {
  return { ...readPicks(shared), [BROWSER]: readPicks(device)[BROWSER] ?? {} };
}

// The voices chosen for `side` of `engine`, by their language.
export function sidePicks(picks, engine, side) {
  const chosen = picks[engine]?.[side];
  return chosen !== null && typeof chosen === 'object' ? chosen : {};
}

// The value of the setting that keeps `engine`'s voices with `id` chosen for `side` in
// `language`, every other choice kept; an empty id goes back to the automatic voice.
export function keepPick(picks, engine, side, language, id) {
  const voices = { ...sidePicks(picks, engine, side) };
  if (id === '') delete voices[base(language)];
  else voices[base(language)] = id;
  const kept = engine === BROWSER ? { [BROWSER]: picks[BROWSER] ?? {} } : Object.fromEntries(Object.entries(picks).filter(([each]) => each !== BROWSER));
  return JSON.stringify({ ...kept, [engine]: { ...(picks[engine] ?? {}), [side]: voices } });
}

// What Settings → Voice lists for `side` in `language`: automatic, naming the voice it reads
// with now, then every voice of the engine for the language, the one chosen marked.
export function sideChoices(voices, language, side, chosen) {
  const own = voices.filter((voice) => base(voice.language) === base(language));
  const picked = own.some((voice) => voice.id === chosen[base(language)]) ? chosen[base(language)] : '';
  const automatic = chooseVoice(voices, language, picked === '' ? chosen : {}, side);
  return [
    { id: '', label: automatic === null ? 'Automatic: the browser picks' : `Automatic: ${voiceNote(automatic)}` },
    ...own.map((voice) => ({ id: voice.id, label: voiceNote(voice) })),
  ].map((choice) => ({ ...choice, chosen: choice.id === picked }));
}

// What to write once to carry over what was kept before, while nothing new is kept: this
// device's engine that wrote down becomes the one of every device, and each voice chosen for
// a language, the browser's and each engine's, becomes both its woman's and its man's voice,
// so that nothing sounds different until the person chooses. `get(key)` gives a setting as
// the kernel told it. Gives `{ writes, resets }`: the values to write, and then the former
// settings to forget, so that it happens once.
export function carriedOver(get) {
  const set = (key) => Boolean(get(key)?.isSet);
  const writes = [];
  if (set(FORMER_WRITER) && !set(WRITER)) writes.push([WRITER, get(FORMER_WRITER).value]);
  const browser = {};
  const engines = {};
  for (const [key, id] of Object.entries(set(FORMER_VOICES) ? readVoices(get(FORMER_VOICES).value) : {})) {
    const [engine, language] = key.includes(':') ? key.split(':') : [BROWSER, key];
    const into = engine === BROWSER ? browser : engines;
    into[engine] ??= { woman: {}, man: {} };
    for (const side of SIDES) into[engine][side][base(language)] = String(id);
  }
  if (Object.keys(browser).length > 0 && !set(BROWSER_PICKS)) writes.push([BROWSER_PICKS, JSON.stringify(browser)]);
  if (Object.keys(engines).length > 0 && !set(PICKS)) writes.push([PICKS, JSON.stringify(engines)]);
  return { writes, resets: [FORMER_WRITER, FORMER_VOICES].filter(set) };
}

// Carry over what was kept before once the settings are read (`store` of settings-store.js);
// a write that fails is tried again at the next reading.
export function carryVoices(store) {
  let carrying = false;
  store.onChange(async (key) => {
    if (key !== null || carrying || !store.loaded) return;
    const { writes, resets } = carriedOver((name) => store.get(name));
    if (writes.length === 0 && resets.length === 0) return;
    carrying = true;
    try {
      for (const [name, value] of writes) store.put(await store.write(name, value));
      for (const name of resets) store.put(await store.reset(name));
    } catch {
      // The connection dropped; the next reading carries over what is left.
    } finally {
      carrying = false;
    }
  });
}

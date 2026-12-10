// The voice engines: the browser's own speech (voice.js), first and chosen by default, and
// the engines plugins contribute (voice-plugin-engines.js), chosen in Settings → Voice as in
// the Ona cockpit: one engine reads aloud for every device (`kernel.voiceSpeaker`) and each
// device chooses the one that writes down what is said (`kernel.voiceListener`). An engine's
// key is the plugin's secret setting in the kernel, never returned to the page.
// `EngineSpeaker` and `EngineListener` are the speaker and the listener of voice-model.js
// that everything spoken and heard goes through: the chosen engine while it can be used,
// else the browser, so that a missing or refused key, or a service that fails, says so once
// and lets a reading or a conversation go on in the browser's voice.

import { RecordingListener, captureAbsence } from './voice-capture.js';
import { base } from './voice-model.js';

export const BROWSER = 'browser';
export const SPEAKER = 'kernel.voiceSpeaker';
export const LISTENER = 'kernel.voiceListener';
// How long an engine that failed for another reason than its key rests before it is tried
// again, in milliseconds.
const REST = 30000;
const SILENCE = 'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=';

export class VoiceEngines {
  // `store` holds the settings, `notify(text)` says a fallback once; `clock()` gives the time.
  constructor({ store, notify = () => {}, clock = () => Date.now() }) {
    Object.assign(this, { store, notify, clock });
    this.failures = new Map();
    this.noticed = new Set();
    this.watchers = [];
    this.extra = [];
    store.onChange((key) => (key === null || key === SPEAKER) && this.voicesChanged());
  }

  // `watcher` learns that the voices of the engine reading aloud may have changed.
  onVoices(watcher) {
    this.watchers.push(watcher);
  }

  voicesChanged() {
    for (const watcher of this.watchers) watcher();
  }

  // The engines of a kind, `speaking` or `listening`: the browser, then those plugins
  // contribute, each `{ id, name, key, state, speaks, listens, voices, speech(), transcript() }`.
  engines(kind) {
    const speaking = kind === 'speaking';
    const extra = this.extra.filter((engine) => (speaking ? engine.speaks : engine.listens));
    return [{ id: BROWSER, name: 'This browser (default)', key: null }, ...extra];
  }

  engine(id, kind) {
    return this.engines(kind).find((engine) => engine.id === id) ?? null;
  }

  chosen(kind) {
    const value = this.store.get(kind === 'speaking' ? SPEAKER : LISTENER)?.value;
    return typeof value === 'string' && value !== '' ? value : BROWSER;
  }

  // Why `id` cannot be used now: its key refused, which lasts until the key changes, or
  // another failure, which rests a while; null while it can.
  failure(id) {
    const failure = this.failures.get(id) ?? null;
    if (failure === null || failure.refused || this.clock() - failure.at < REST) return failure;
    this.failures.delete(id);
    return null;
  }

  usable(id, kind) {
    if (id === BROWSER) return true;
    const engine = this.engine(id, kind);
    return engine !== null && (engine.state ?? null) === null && this.failure(id) === null;
  }

  // The engine that reads aloud or listens now: the chosen one while it can, else the browser.
  effective(kind) {
    const chosen = this.chosen(kind);
    return this.usable(chosen, kind) ? chosen : BROWSER;
  }

  // `id` failed with `error`: said once, and the browser takes over while it rests.
  failed(id, error) {
    const refused = Boolean(error?.refused);
    this.failures.set(id, { message: error?.reason ?? error?.message ?? String(error), refused, at: this.clock() });
    this.say(`${this.failures.get(id).message}. The browser's own voice takes over for now.`);
    this.voicesChanged();
  }

  // The chosen engine of `kind` is not in use: why, once. A failure already said
  // takes the place of the engine's own state, so that "needs a key" is not said
  // after "key refused".
  fellBack(kind) {
    const chosen = this.chosen(kind);
    const engine = chosen === BROWSER ? null : this.engine(chosen, kind);
    if (engine === null) return;
    if (this.failures.has(chosen)) return;
    if (engine.state) this.say(engine.state);
  }

  say(text) {
    if (this.noticed.has(text)) return;
    this.noticed.add(text);
    this.notify(text);
  }

  // The voices of `id`, as a speaker gives them.
  voices(id) {
    const plugin = this.extra.find((engine) => engine.id === id);
    return plugin !== undefined ? plugin.voices : [];
  }

  // The parts `id` reads `spoken` in, or null for the reader's own.
  parts(id, spoken) {  // eslint-disable-line no-unused-vars
    return null;
  }

  // One part read aloud by `id`, as a recording.
  async speech(id, part, { language, voice, signal }) {
    const plugin = this.extra.find((engine) => engine.id === id);
    if (plugin !== undefined) return plugin.speech(part, { language, voice, signal });
    throw new Error(`No engine ${id}`);
  }

  // What was said in a recording, written down by `id` in `language` ('pl', 'en').
  async transcript(id, audio, language) {
    const plugin = this.extra.find((engine) => engine.id === id);
    if (plugin !== undefined) return plugin.transcript(audio, language);
    throw new Error(`No engine ${id}`);
  }
}

// The speaker of voice-model.js in the engine that reads aloud: the browser's own speech, or
// the engine's recordings played in this page at the chosen speed, the next part asked for
// while one plays. A part the engine fails to give is read by the browser instead.
export class EngineSpeaker {
  constructor({ engines, browser, scope = window }) {
    Object.assign(this, { engines, browser, scope });
    this.audio = null;
    this.ready = new Map();
  }

  get engine() {
    return this.engines.effective('speaking');
  }

  get available() {
    return this.engine !== BROWSER || this.browser.available;
  }

  onVoices(handler) {
    this.browser.onVoices?.(handler);
    this.engines.onVoices(handler);
  }

  voices() {
    const { engine } = this;
    return engine === BROWSER ? this.browser.voices() : this.engines.voices(engine);
  }

  pieces(spoken) {
    return this.engines.parts(this.engine, spoken);
  }

  utter(text, { language, voice, rate, onEnd, next = null }) {
    const { engine } = this;
    if (engine === BROWSER) {
      this.engines.fellBack('speaking');
      return this.browser.utter(text, { language, voice, rate, onEnd });
    }
    const asked = { language: base(language), voice: voice?.id ?? null };
    const audio = this.player();
    const recording = this.take(engine, text, asked);
    if (next !== null) this.take(engine, next, asked, true);
    let over = false;
    let instead = null;
    const end = (error = null) => {
      if (over) return;
      over = true;
      audio.onended = null;
      audio.onerror = null;
      onEnd(error);
    };
    recording.then((address) => {
      if (over) return;
      audio.onended = () => end();
      audio.onerror = () => end('audio');
      audio.src = address;
      audio.playbackRate = rate;
      audio.play().catch((error) => end(error?.name === 'NotAllowedError' ? 'not-allowed' : 'audio'));
    }, (error) => {
      if (over || error?.name === 'AbortError') return;
      this.engines.failed(engine, error);
      if (!this.browser.available) end();
      else instead = this.browser.utter(text, { language, voice: null, rate, onEnd: end });
    });
    return {
      stop: () => {
        over = true;
        audio.pause();
        instead?.stop();
        this.drop();
      },
    };
  }

  // Why: iOS plays sound only from an element started inside a tap; one started there on
  // silence may play later too, so a part that arrives after the tap is still heard.
  player() {
    if (this.audio === null) {
      this.audio = new this.scope.Audio();
      this.audio.src = SILENCE;
      this.audio.play().catch(() => {});
    }
    return this.audio;
  }

  // The address of the recording of `text`, asked for once: kept when `early`, for the
  // utterance that takes it next.
  take(engine, text, asked, early = false) {
    const id = JSON.stringify([engine, text, asked.language, asked.voice]);
    let kept = this.ready.get(id);
    if (kept === undefined) {
      const signal = new AbortController();
      const address = this.engines.speech(engine, text, { ...asked, signal: signal.signal }).then((blob) => URL.createObjectURL(blob));
      kept = { address, signal };
      address.catch(() => {});
    }
    if (early) this.ready.set(id, kept);
    else this.ready.delete(id);
    return kept.address;
  }

  // Forget the recordings asked for early, once the reading stops.
  drop() {
    for (const { address, signal } of this.ready.values()) {
      signal.abort();
      address.then((url) => URL.revokeObjectURL(url), () => {});
    }
    this.ready.clear();
  }
}

// The listener of voice-model.js in the engine that writes down what is said on this
// device: the browser's own listening, or recordings cut at the person's pauses and written
// down by the engine (voice-capture.js). An engine that fails hands the listening, as it
// goes on, to the browser.
export class EngineListener {
  constructor({ engines, browser, scope = window, open = undefined }) {
    Object.assign(this, { engines, browser, scope, open });
  }

  get engine() {
    return this.engines.effective('listening');
  }

  get available() {
    return this.engine === BROWSER ? this.browser.available : captureAbsence(this.scope) === null;
  }

  get reason() {
    return this.engine === BROWSER ? this.browser.reason : captureAbsence(this.scope);
  }

  start(options) {
    const { engine } = this;
    if (engine === BROWSER) {
      this.engines.fellBack('listening');
      return this.browser.start(options);
    }
    const handle = { inner: null, stop: () => handle.inner?.stop() };
    const fallBack = (error) => {
      this.engines.failed(engine, error);
      handle.inner?.stop();
      delete handle.finish;
      options.onBusy?.(false);
      if (this.browser.available) handle.inner = this.browser.start(options);
      else options.onEnd('network');
    };
    const recorder = new RecordingListener({
      transcribe: (audio, language) => this.engines.transcript(engine, audio, base(language)),
      scope: this.scope,
      ...(this.open === undefined ? {} : { open: this.open }),
    });
    handle.inner = recorder.start({ ...options, onFailure: fallBack });
    handle.finish = () => handle.inner.finish();
    return handle;
  }
}

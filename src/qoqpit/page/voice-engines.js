// The voice engines: the browser's own speech (voice.js), first and chosen by default, and
// the cloud services of voice-cloud.js, chosen in Settings → Voice as in the Ona cockpit:
// one engine reads aloud for every device (`kernel.voiceSpeaker`) and each device chooses the
// one that writes down what is said (`kernel.voiceListener`). A service's key is this
// device's alone, kept in the browser's storage, never in Qoqpit's data, settings or
// copies. `EngineSpeaker` and `EngineListener` are the speaker and the listener of
// voice-model.js that everything spoken and heard goes through: the chosen engine while it
// can be used, else the browser, so that a missing or refused key, or a service that fails,
// says so once and lets a reading or a conversation go on in the browser's voice.

import { RecordingListener, captureAbsence } from './voice-capture.js';
import { ELEVEN_MODELS, SERVICES, accountVoices, serviceParts, serviceSpeech, serviceTranscript, serviceVoices } from './voice-cloud.js';
import { base } from './voice-model.js';

export const BROWSER = 'browser';
export const SPEAKER = 'kernel.voiceSpeaker';
export const LISTENER = 'kernel.voiceListener';
const KEY = 'qoqpit.voiceKey.';
const MODEL = 'qoqpit.voiceModel.elevenlabs';
// How long an engine that failed for another reason than its key rests before it is tried
// again, in milliseconds.
const REST = 30000;
const SILENCE = 'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=';

export class VoiceEngines {
  // `store` holds the settings, `storage` this device's own values, `notify(text)` says a
  // fallback once; `clock()` gives the time.
  constructor({ store, storage, notify = () => {}, fetcher = (...args) => fetch(...args), clock = () => Date.now() }) {
    Object.assign(this, { store, storage, notify, fetcher, clock });
    this.failures = new Map();
    this.accounts = new Map();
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

  // The engines of a kind, `speaking` or `listening`: the browser, the services, then those
  // `extra` adds (voice-engine plugins), each `{ id, name, key }`, `key` naming the service
  // whose key it needs, or null.
  engines(kind) {
    const speaking = kind === 'speaking';
    const services = Object.entries(SERVICES)
      .filter(([, service]) => (speaking ? service.speaks : service.listens))
      .map(([id, service]) => ({ id, name: speaking ? service.name : service.listening, key: id, about: service.about }));
    const extra = this.extra.filter((engine) => (speaking ? engine.speaks : engine.listens));
    return [{ id: BROWSER, name: 'This browser (default)', key: null }, ...services, ...extra];
  }

  engine(id, kind) {
    return this.engines(kind).find((engine) => engine.id === id) ?? null;
  }

  chosen(kind) {
    const value = this.store.get(kind === 'speaking' ? SPEAKER : LISTENER)?.value;
    return typeof value === 'string' && value !== '' ? value : BROWSER;
  }

  key(service) {
    return (this.storage.getItem(KEY + service) ?? '').trim();
  }

  // Keep `value` as this device's key for `service`, or forget it for an empty one; a new key
  // is tried again at once.
  setKey(service, value) {
    const key = value.trim();
    if (key === '') this.storage.removeItem(KEY + service);
    else this.storage.setItem(KEY + service, key);
    this.failures.delete(service);
    this.accounts.delete(service);
    this.noticed.clear();
    this.voicesChanged();
  }

  model() {
    const kept = this.storage.getItem(MODEL);
    return ELEVEN_MODELS.some((model) => model.id === kept) ? kept : ELEVEN_MODELS[0].id;
  }

  setModel(id) {
    this.storage.setItem(MODEL, id);
  }

  // Why `id` cannot be used now: its key refused, which lasts until the key changes, or
  // another failure, which rests a while; null while it can.
  failure(id) {
    const failure = this.failures.get(id) ?? null;
    if (failure === null || failure.refused || this.clock() - failure.at < REST) return failure;
    this.failures.delete(id);
    return null;
  }

  missingKey(id, kind) {
    const engine = this.engine(id, kind);
    return engine !== null && engine.key !== null && this.key(engine.key) === '';
  }

  usable(id, kind) {
    if (id === BROWSER) return true;
    const engine = this.engine(id, kind);
    return engine !== null && (engine.state ?? null) === null && !this.missingKey(id, kind) && this.failure(id) === null;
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

  // The chosen engine of `kind` is not in use: why, once.
  fellBack(kind) {
    const chosen = this.chosen(kind);
    const engine = chosen === BROWSER ? null : this.engine(chosen, kind);
    if (engine === null) return;
    if (engine.state) this.say(engine.state);
    else if (this.missingKey(chosen, kind)) {
      const doing = kind === 'speaking' ? 'speaking with the browser\'s voice' : 'listening with the browser';
      this.say(`No ${SERVICES[engine.key].name} key on this device: ${doing}. Add it in Settings → Voice.`);
    }
  }

  say(text) {
    if (this.noticed.has(text)) return;
    this.noticed.add(text);
    this.notify(text);
  }

  // The voices of `id`, as a speaker gives them; an account's own are read once a key is set.
  voices(id) {
    const plugin = this.extra.find((engine) => engine.id === id);
    if (plugin !== undefined) return plugin.voices;
    if (!(id in SERVICES)) return [];
    if (!this.accounts.has(id) && this.key(id) !== '') {
      this.accounts.set(id, null);
      accountVoices(id, this.key(id), this.fetcher).then((voices) => {
        this.accounts.set(id, voices);
        this.voicesChanged();
      }, () => {});
    }
    return serviceVoices(id, this.accounts.get(id) ?? null);
  }

  // The parts `id` reads `spoken` in, or null for the reader's own.
  parts(id, spoken) {
    if (id === BROWSER) return null;
    return serviceParts(spoken, SERVICES[id]?.short ?? true);
  }

  // One part read aloud by `id`, as a recording.
  async speech(id, part, { language, voice, signal }) {
    const plugin = this.extra.find((engine) => engine.id === id);
    if (plugin !== undefined) return plugin.speech(part, { language, voice, signal });
    return serviceSpeech(id, part, { key: this.key(id), language, voice, model: this.model(), signal, fetcher: this.fetcher });
  }

  // What was said in a recording, written down by `id` in `language` ('pl', 'en').
  async transcript(id, audio, language) {
    const plugin = this.extra.find((engine) => engine.id === id);
    if (plugin !== undefined) return plugin.transcript(audio, language);
    return serviceTranscript(id, audio, { key: this.key(id), language, fetcher: this.fetcher });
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

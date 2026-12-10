// The voice engines plugins add (`kernel.voiceEngines.*`), such as the local voice, offered
// in Settings → Voice beside the browser and the cloud services (voice-engines.js): each
// reads aloud and writes down through the kernel, the audio as base64. An engine says in its
// `state` why it cannot be used yet, such as while it installs; the browser stands in
// meanwhile, and the list is read again until it is ready. A chosen engine that is not
// ready is asked to get ready once per page, so that a voice whose folder was removed is
// installed again on its first use.

const AGAIN = 5000;

export class PluginEngines {
  constructor({ kernel, engines, scope = window }) {
    Object.assign(this, { kernel, engines, scope });
    this.asked = new Set();
    this.timer = null;
  }

  start() {
    this.kernel.on('kernel.plugins.changed', () => this.load());
    this.kernel.onStatus((status) => status === 'connected' && this.load());
  }

  async load() {
    let listed;
    try {
      ({ engines: listed } = await this.kernel.call('kernel.voiceEngines.list'));
    } catch {
      return;
    }
    this.engines.extra = listed.map((engine) => this.entry(engine));
    this.engines.voicesChanged();
    const chosen = ['speaking', 'listening'].map((kind) => this.engines.chosen(kind));
    const waiting = listed.filter((engine) => engine.state !== null && chosen.includes(engine.id));
    for (const engine of waiting) if (!this.asked.has(engine.id)) this.prepare(engine.id);
    this.scope.clearTimeout(this.timer);
    if (waiting.length > 0) this.timer = this.scope.setTimeout(() => this.load(), AGAIN);
  }

  async prepare(id) {
    this.asked.add(id);
    try {
      await this.kernel.call('kernel.voiceEngines.prepare', { engine: id });
    } catch {
      // Why: the list read next says why the engine is not ready.
    }
    await this.load();
  }

  entry({ id, name, speaks, listens, state, voices }) {
    const kernel = this.kernel;
    return {
      id,
      name,
      key: null,
      speaks,
      listens,
      state,
      voices: voices.map((voice) => ({
        id: voice.id,
        name: voice.name,
        language: voice.language,
        local: true,
        service: name,
        isDefault: voice.isDefault,
        gender: voice.gender ?? null,
      })),
      chosen: () => this.prepare(id),
      async speech(part, { language, voice }) {
        const asked = { engine: id, text: part, language: supported(language), voice };
        const { audio, type } = await kernel.call('kernel.voiceEngines.speak', asked);
        return new Blob([decoded(audio)], { type });
      },
      async transcript(audio, language) {
        const sent = encoded(new Uint8Array(await audio.arrayBuffer()));
        const asked = { engine: id, audio: sent, language: supported(language) };
        return (await kernel.call('kernel.voiceEngines.transcribe', asked)).text;
      },
    };
  }
}

function supported(language) {
  return language === 'pl' ? 'pl' : 'en';
}

function decoded(text) {
  return Uint8Array.from(atob(text), (character) => character.charCodeAt(0));
}

function encoded(bytes) {
  let text = '';
  for (let at = 0; at < bytes.length; at += 0x8000) text += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  return btoa(text);
}

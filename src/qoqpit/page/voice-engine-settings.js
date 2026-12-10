// The two cards of Settings → Voice (voice-settings.js): Reads aloud, the engine that reads
// aloud, and Writes down, the engine that writes down what is said (voice-engines.js), each
// chosen once for every device from a list with the browser first and chosen by default;
// under a chosen engine, why it is not in use when it is not, the key of its service, kept
// on this device only and shown only as set or not, and ElevenLabs' model, then what the
// Voice page adds to the card. Choosing a service whose key this device lacks asks for the
// key at once; a key is typed in a field shown on demand, so no empty field waits.

import { ELEVEN_MODELS, SERVICES } from './voice-cloud.js';
import { BROWSER, SPEAKER, WRITER } from './voice-engines.js';
import { element } from './setting-row.js';

const KINDS = {
  speaking: {
    key: SPEAKER,
    label: 'Reads aloud',
    about: 'Answers, notes, selections and the conversation, on every device. The browser\'s own voices are free and may keep the text on this device; a cloud service sounds more natural and is paid there, with this device\'s key.',
    instead: 'answers are read in this browser\'s voice',
  },
  listening: {
    key: WRITER,
    label: 'Writes down',
    about: 'What you dictate and say in the conversation, on every device. A cloud service hears a recording of each phrase, cut at your pauses, and its words arrive a moment after the pause.',
    instead: 'this browser listens',
  },
};

// Why the engine `id` chosen for `kind` is not in use, or null while it is.
export function engineNote(engines, kind, id) {
  if (id === BROWSER) return null;
  const engine = engines.engine(id, kind);
  const { instead } = KINDS[kind];
  if (engine === null) return `This engine is not offered now, so ${instead}.`;
  if (engines.missingKey(id, kind)) return `No ${SERVICES[engine.key].name} key on this device yet, so ${instead} until you set one.`;
  const failure = engines.failure(id);
  if (failure !== null) return `${failure.message}. Meanwhile ${instead}.`;
  return engine.state ?? null;
}

export class EngineSettings {
  // `store` and `settings` are the settings' store and window, `page` the Voice page's id.
  constructor({ engines, store, settings, page }) {
    Object.assign(this, { engines, store, settings, page });
    this.asking = null;
  }

  // The card of `kind`: its engine, the key its service needs, unless reading aloud already
  // asks for it, and ElevenLabs' model; then `rows`, and `about` under the engine.
  card(kind, { rows = [], about = null } = {}) {
    const card = element('div', `set-card voice-engines voice-${kind}`);
    card.append(this.choice(kind, about));
    const service = this.service(kind);
    if (service !== null && (kind === 'speaking' || service !== this.service('speaking'))) card.append(this.keyRow(service));
    if (kind === 'speaking' && this.engines.chosen(kind) === 'elevenlabs') card.append(this.modelRow());
    card.append(...rows);
    return card;
  }

  service(kind) {
    return this.engines.engine(this.engines.chosen(kind), kind)?.key ?? null;
  }

  choice(kind, about = null) {
    const { label } = KINDS[kind];
    const chosen = this.engines.chosen(kind);
    const id = `voice-engine-${kind}`;
    const select = document.createElement('select');
    select.id = id;
    for (const engine of this.engines.engines(kind)) {
      const missing = engine.key !== null && this.engines.key(engine.key) === '';
      select.append(new Option(missing ? `${engine.name}: no key on this device` : engine.name, engine.id, false, engine.id === chosen));
    }
    if (![...select.options].some((option) => option.value === chosen)) {
      select.append(new Option(`${chosen}: not offered now`, chosen, false, true));
    }
    select.addEventListener('change', () => this.choose(kind, select.value));
    const control = element('div', 'set-ctl');
    control.append(select);
    const text = element('div', 'set-text');
    const line = element('div', 'set-label-line');
    const name = element('label', 'set-label', label);
    name.htmlFor = id;
    line.append(name);
    text.append(line, element('p', '', KINDS[kind].about));
    if (about !== null) text.append(about);
    const note = engineNote(this.engines, kind, chosen);
    if (note !== null) {
      const warning = element('p', 'set-foot warn voice-engine-note', note);
      warning.setAttribute('role', 'status');
      text.append(warning);
    }
    const row = element('div', 'set-row');
    row.dataset.engine = kind;
    row.append(text, control);
    return row;
  }

  async choose(kind, id) {
    const engine = this.engines.engine(id, kind);
    this.asking = engine?.key && this.engines.key(engine.key) === '' ? engine.key : null;
    try {
      this.store.put(await this.store.write(KINDS[kind].key, id));
      this.settings.saved();
    } catch {
      this.asking = null;
    }
    engine?.chosen?.();
    this.settings.refresh(this.page);
  }

  // A service's key: whether this device has one, Set or Replace and Remove; the field shows
  // only while a key is typed, and opens by itself for a service just chosen without one.
  keyRow(service) {
    const { name, keyFrom } = SERVICES[service];
    const row = element('div', 'set-row');
    row.dataset.voiceKey = service;
    const id = `voice-key-${service}`;
    const text = element('div', 'set-text');
    const line = element('div', 'set-label-line');
    const label = element('label', 'set-label', `${name} key`);
    label.htmlFor = id;
    line.append(label, element('span', 'set-scope', 'This device only'));
    text.append(line, element('p', '', `Kept in this browser only, never in Qoqpit's data, settings or copies. From ${keyFrom}.`));
    const control = element('div', 'set-ctl');
    const has = this.engines.key(service) !== '';
    const state = element('span', 'set-secret', has ? 'Set' : 'Not set');
    const set = button(has ? 'Replace' : 'Set');
    const remove = button('Remove');
    remove.hidden = !has;
    const form = element('form', 'set-secret-form');
    form.hidden = true;
    const input = document.createElement('input');
    input.type = 'password';
    input.id = id;
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.setAttribute('aria-label', `${name} API key`);
    const save = element('button', 'small primary', 'Save');
    save.type = 'submit';
    const cancel = button('Cancel');
    form.append(input, save, cancel);
    const open = () => {
      form.hidden = false;
      set.hidden = true;
      remove.hidden = true;
      state.hidden = true;
      input.focus();
    };
    set.addEventListener('click', open);
    const close = () => {
      this.asking = null;
      this.settings.refresh(this.page);
    };
    cancel.addEventListener('click', close);
    remove.addEventListener('click', () => this.keep(service, ''));
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (input.value.trim() !== '') this.keep(service, input.value);
    });
    input.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      close();
    });
    control.append(state, set, remove, form);
    row.append(text, control);
    if (this.asking === service) queueMicrotask(open);
    return row;
  }

  keep(service, value) {
    this.asking = null;
    this.engines.setKey(service, value);
    this.settings.saved();
    this.settings.refresh(this.page);
  }

  modelRow() {
    const id = 'voice-eleven-model';
    const select = document.createElement('select');
    select.id = id;
    for (const model of ELEVEN_MODELS) select.append(new Option(model.label, model.id, false, model.id === this.engines.model()));
    select.addEventListener('change', () => {
      this.engines.setModel(select.value);
      this.settings.saved();
    });
    const text = element('div', 'set-text');
    const line = element('div', 'set-label-line');
    const label = element('label', 'set-label', 'ElevenLabs model');
    label.htmlFor = id;
    line.append(label, element('span', 'set-scope', 'This device only'));
    text.append(line, element('p', '', 'The model ElevenLabs reads with.'));
    const control = element('div', 'set-ctl');
    control.append(select);
    const row = element('div', 'set-row');
    row.append(text, control);
    return row;
  }
}

function button(text) {
  const node = element('button', 'small ghost', text);
  node.type = 'button';
  return node;
}

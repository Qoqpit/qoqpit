// The Voice engine section of Settings → Voice (voice-settings.js): which engine reads aloud,
// for every device, and which writes down what is said on this device (voice-engines.js),
// each a list with the browser first and chosen by default; under a chosen engine, why it is
// not in use when it is not, and the engine's own row drawn from its plugin's description.
// Choosing an engine whose plugin needs a key draws its key field at once; a key is typed in
// a field shown on demand, so no empty field waits.

import { BROWSER, LISTENER, SPEAKER } from './voice-engines.js';
import { element } from './setting-row.js';

const KINDS = {
  speaking: {
    key: SPEAKER,
    label: 'Reads aloud',
    about: 'Answers, notes, selections and the conversation, on every device. The browser\'s own voices are free and may keep the text on this device; a cloud service sounds more natural and is paid there.',
    instead: 'answers are read in this browser\'s voice',
  },
  listening: {
    key: LISTENER,
    label: 'Writes down',
    about: 'What you dictate and say in the conversation, on this device. A cloud service hears a recording of each phrase, cut at your pauses, and its words arrive a moment after the pause.',
    instead: 'this browser listens',
  },
};

// Why the engine `id` chosen for `kind` is not in use, or null while it is.
export function engineNote(engines, kind, id) {
  if (id === BROWSER) return null;
  const engine = engines.engine(id, kind);
  const { instead } = KINDS[kind];
  if (engine === null) return `This engine is not offered now, so ${instead}.`;
  if (engine.state) return `${engine.state} Meanwhile ${instead}.`;
  const failure = engines.failure(id);
  if (failure !== null) return `${failure.message}. Meanwhile ${instead}.`;
  return null;
}

export class EngineSettings {
  // `store` and `settings` are the settings' store and window, `page` the Voice page's id.
  constructor({ engines, store, settings, page }) {
    Object.assign(this, { engines, store, settings, page });
    this.asking = null;
  }

  // The section's card: both engines, then the key row the chosen engine needs.
  card() {
    const card = element('div', 'set-card voice-engines');
    card.append(this.choice('speaking'), this.choice('listening'));
    return card;
  }

  choice(kind) {
    const { key, label, about } = KINDS[kind];
    const chosen = this.engines.chosen(kind);
    const id = `voice-engine-${kind}`;
    const select = document.createElement('select');
    select.id = id;
    for (const engine of this.engines.engines(kind)) {
      select.append(new Option(engine.name, engine.id, false, engine.id === chosen));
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
    if (kind === 'listening') line.append(element('span', 'set-scope', 'This device only'));
    text.append(line, element('p', '', about));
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
    try {
      this.store.put(await this.store.write(KINDS[kind].key, id));
      this.settings.saved();
    } catch {
      // Refused, keep as it was.
    }
    this.settings.refresh(this.page);
  }
}

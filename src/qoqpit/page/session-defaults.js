// Settings → Default sessions: what a new session of each harness starts with when the
// person names nothing else, one titled card per harness: its model source, model, effort,
// permission mode and, where the harness takes one, auto-compact size. They are Qoqpit's
// own settings (`kernel.sessionDefaults`), which the New session form opens with and the
// kernel gives the harness through its start options; the harness's own configuration is
// left as it is. The models are those of the first computer that can be reached. Under the
// harnesses, the answer length new sessions ask for (answer-length.js).

import { LENGTH_SETTING, LengthSettings } from './answer-length.js';
import { placeChoices } from './session-preparation.js';
import { errorText } from './settings-store.js';
import { FIELDS, showModeNote, startChoices } from './start-fields.js';
import { VOICE_PAGE } from './voice-settings.js';

export class DefaultSessions {
  constructor({ kernel, settings }) {
    this.kernel = kernel;
    this.settings = settings;
    this.lengths = new LengthSettings({ kernel, settings, openVoice: () => settings.open(VOICE_PAGE) });
  }

  page() {
    return { id: 'default-sessions', label: 'Default sessions', icon: 'plus', render: (body) => this.render(body), keys: [LENGTH_SETTING] };
  }

  async render(body) {
    const loading = element('p', 'set-empty', 'Loading…');
    body.append(loading, ...this.lengths.nodes());
    try {
      const [{ harnesses }, { harnesses: defaults }, { places }] = await Promise.all([
        this.kernel.call('kernel.harnesses.list'),
        this.kernel.call('kernel.sessionDefaults.list'),
        this.kernel.call('kernel.terminals.list'),
      ]);
      const place = placeChoices(places).find((choice) => !choice.disabled)?.value ?? null;
      const cards = harnesses.map((harness) => new HarnessCard(this, harness, place,
        defaults.find((entry) => entry.harness === harness.id) ?? { harness: harness.id }));
      loading.replaceWith(...cards.map((card) => card.node));
      await Promise.all(cards.map((card) => card.load()));
    } catch (error) {
      loading.textContent = `Default sessions are unavailable: ${errorText(error)}`;
    }
  }
}

// One harness's defaults. Every change keeps them all at once; a refused one keeps the
// stored ones and says why.
class HarnessCard {
  constructor(page, harness, place, kept) {
    this.page = page;
    this.harness = harness;
    this.place = place;
    this.kept = kept;
    this.list = null;
    this.node = element('section', 'default-session');
    this.node.dataset.harness = harness.id;
    this.node.setAttribute('aria-label', harness.name);
    this.card = element('div', 'set-card');
    this.node.append(element('h4', 'set-section', harness.name), this.card);
    this.source = this.row('source', 'Model source', 'Where its model comes from.');
    this.model = this.row('model', 'Model', 'Used where its source gives it.');
    this.fields = Object.fromEntries(FIELDS.map(({ name, label }) => [name, this.row(name, label, NOTES[name])]));
    this.note = element('p', 'mode-note');
    this.fields.permissionMode.closest('.set-row').append(this.note);
    for (const select of [this.source, this.model, ...Object.values(this.fields)]) {
      select.addEventListener('change', () => this.save(select));
    }
  }

  row(name, label, note) {
    const row = element('div', 'set-row');
    const text = element('div', 'set-text');
    const id = `default-${this.harness.id}-${name}`.replace(/[^A-Za-z0-9_-]/g, '-');
    const title = element('label', 'set-label', label);
    title.htmlFor = id;
    text.append(title, element('p', '', note));
    const control = element('div', 'set-ctl');
    const select = document.createElement('select');
    select.id = id;
    select.name = name;
    control.append(select);
    row.append(text, control);
    this.card.append(row);
    return select;
  }

  async load() {
    if (this.place !== null) {
      try {
        this.list = await this.page.kernel.call('kernel.modelSources.list',
          { harness: this.harness.id, place: this.place });
      } catch {
        this.list = null;
      }
    }
    this.draw();
  }

  sources() {
    return this.list?.sources ?? [];
  }

  draw() {
    const kept = this.kept;
    const sources = this.sources();
    const source = kept.source ?? this.list?.default ?? '';
    fillSelect(this.source, sources.map((entry) => ({ value: entry.id, label: entry.name })), source);
    this.source.closest('.set-row').hidden = sources.length < 2;
    const models = sources.find((entry) => entry.id === source)?.models ?? [];
    const model = models.find((entry) => entry.id === kept.model) ?? null;
    fillSelect(this.model, [{ value: '', label: 'Default model' },
      ...models.map((entry) => ({ value: entry.id, label: entry.name }))], model?.id ?? '');
    this.choices = startChoices(this.harness, model, kept);
    for (const { name } of FIELDS) {
      const { choices, chosen } = this.choices[name];
      fillSelect(this.fields[name], choices, chosen);
      this.fields[name].closest('.set-row').hidden = choices.length === 0;
    }
    showModeNote(this.note, this.choices, this.fields.permissionMode.value);
  }

  async save(select) {
    const wanted = {
      harness: this.harness.id,
      source: this.source.value || null,
      model: this.model.value || null,
      ...Object.fromEntries(FIELDS.map(({ name }) => [name, this.fields[name].value || null])),
    };
    if (select === this.source) wanted.model = null;
    const row = select.closest('.set-row');
    try {
      this.kept = await this.page.kernel.call('kernel.sessionDefaults.set', wanted);
      row.querySelector('.set-error')?.remove();
      this.page.settings.saved();
    } catch (error) {
      let said = row.querySelector('.set-error');
      if (said === null) {
        said = element('p', 'set-error');
        said.setAttribute('role', 'alert');
        row.append(said);
      }
      said.textContent = errorText(error);
    }
    this.draw();
  }
}

const NOTES = {
  effort: 'Used where the model takes it.',
  permissionMode: 'What the agent may do without asking you.',
  compact: 'When the conversation is compacted.',
};

function fillSelect(select, choices, chosen) {
  select.replaceChildren(...choices.map(({ value, label }) => new Option(label, value)));
  select.value = chosen;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

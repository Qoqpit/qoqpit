// Settings → Default sessions, as the Ona cockpit's group of pages: All agents, with what the
// New session window opens with for every agent (the agent, the folder, the place, whether
// to work in a Git worktree, PRoot) and the answer length, then one page per harness with
// its logo: its model source, model, effort, permission mode and, where the harness takes
// one, auto-compact size, what Start lets it trust and the settings of the plugin that
// gives it, which then has no page of its own. The window's defaults are the
// kernel's `kernel.sessions.*` settings; a harness's are `kernel.sessionDefaults`, which
// the kernel gives the harness through its start options, leaving the harness's own
// configuration as it is. The models are those of the first computer that can be reached.

import { LENGTH_SETTING, LengthSettings } from './answer-length.js';
import { recentFolders, WINDOW_SETTINGS } from './session-create.js';
import { placeChoices } from './session-preparation.js';
import { errorText } from './settings-store.js';
import { FIELDS, showModeNote, startChoices } from './start-fields.js';
import { VOICE_PAGE } from './voice-settings.js';

export const DEFAULT_SESSIONS = 'default-sessions';
const GROUP = 'Default sessions';
const LEAD = 'Used by every new session of this agent. Running sessions keep theirs; the New '
  + 'session window can change any of them for one session, under Advanced.';
const OWN = 'Agent settings';
const TRUST = 'Start lets the agent trust the session\'s folder and the hooks it asks to review.';
const OTHER = '\u0000other';

// What the agent's choice offers: the first agent offered, named, then each agent.
export function agentOptions(harnesses) {
  const first = harnesses[0]?.name;
  return [
    { value: '', label: first ? `First offered: ${first}` : 'The first agent offered' },
    ...harnesses.map((harness) => ({ value: harness.id, label: harness.name, mark: harness.mark ?? null })),
  ];
}

// What the place's choice offers: the first place that can be reached, named, then each.
export function placeOptions(places) {
  const choices = placeChoices(places);
  const first = choices.find((choice) => !choice.disabled)?.label;
  return [
    { value: '', label: first ? `First that answers: ${first}` : 'The first place that answers' },
    ...choices.map(({ value, label }) => ({ value, label })),
  ];
}

// What the folder's choice offers: the last session's folder, named, the folders of the
// latest sessions, the kept one, and a folder typed in.
export function folderOptions(recent, kept) {
  const folders = [...new Set([kept, ...recent].filter(Boolean))];
  return [
    { value: '', label: recent[0] ? `The last session's folder (${recent[0]})` : 'The last session\'s folder' },
    ...folders.map((folder) => ({ value: folder, label: folder })),
    { value: OTHER, label: 'Another folder…' },
  ];
}

export class DefaultSessions {
  constructor({ kernel, settings, sessions = () => [] }) {
    this.kernel = kernel;
    this.settings = settings;
    this.sessions = sessions;
    this.harnesses = [];
    this.lengths = new LengthSettings({ settings, openVoice: () => settings.open(VOICE_PAGE) });
  }

  // Add All agents now and a page for each harness once the harnesses are read, again
  // whenever the plugins change.
  addPages() {
    this.settings.addPage(this.allPage());
    this.kernel.onReady?.(() => this.readHarnesses());
    this.kernel.on?.('kernel.plugins.changed', () => this.readHarnesses());
  }

  async readHarnesses() {
    try {
      ({ harnesses: this.harnesses } = await this.kernel.call('kernel.harnesses.list'));
    } catch {
      return;
    }
    this.settings.replacePages(GROUP, [this.allPage(), ...this.harnesses.map((harness) => this.harnessPage(harness))]);
  }

  allPage() {
    const keys = [...Object.values(WINDOW_SETTINGS), LENGTH_SETTING];
    return { id: DEFAULT_SESSIONS, group: GROUP, label: 'All agents', icon: 'plus', render: (body) => this.renderAll(body), keys };
  }

  harnessPage(harness) {
    return { id: `default-session-${harness.id}`, group: GROUP, label: harness.name, mark: harness.mark ?? null, icon: 'prompt', plugin: harness.plugin ?? null, render: (body) => this.renderHarness(body, harness) };
  }

  async renderAll(body) {
    const card = element('div', 'set-card window-defaults');
    body.append(element('h4', 'set-section', 'New session window'), card);
    const store = this.settings.store;
    const value = (key) => store.get(key)?.value ?? '';
    const keep = (key, row) => (wanted) => this.write(key, wanted, row);
    let places = [];
    try {
      ({ places } = await this.kernel.call('kernel.terminals.list'));
    } catch {
      // The place is offered by its id alone.
    }
    const recent = recentFolders(this.sessions());
    const agent = choiceRow('Agent', 'Chosen when the window opens.', agentOptions(this.harnesses), value(WINDOW_SETTINGS.harness));
    agent.onPick = keep(WINDOW_SETTINGS.harness, agent.node);
    const folder = new FolderRow(recent, value(WINDOW_SETTINGS.folder));
    folder.onPick = keep(WINDOW_SETTINGS.folder, folder.node);
    const place = choiceRow('Place', 'The computer a new session runs on.', placeOptions(places), value(WINDOW_SETTINGS.place));
    place.onPick = keep(WINDOW_SETTINGS.place, place.node);
    card.append(agent.node, folder.node, place.node, ...this.settings.settingRows([WINDOW_SETTINGS.worktree, WINDOW_SETTINGS.proot]).children);
    body.append(...this.lengths.nodes());
  }

  async write(key, wanted, row) {
    try {
      this.settings.store.put(await this.settings.store.write(key, wanted));
      showError(row, null);
      this.settings.saved();
    } catch (error) {
      showError(row, errorText(error));
    }
  }

  async renderHarness(body, harness) {
    body.append(element('p', 'set-about', LEAD));
    const loading = element('p', 'set-empty', 'Loading…');
    body.append(loading, ...(harness.plugin ? this.settings.pluginParts(harness.plugin, OWN) : []));
    try {
      const [{ harnesses: defaults }, { places }] = await Promise.all([
        this.kernel.call('kernel.sessionDefaults.list'),
        this.kernel.call('kernel.terminals.list'),
      ]);
      const place = placeChoices(places).find((choice) => !choice.disabled)?.value ?? null;
      const card = new HarnessCard(this, harness, place, defaults.find((entry) => entry.harness === harness.id) ?? { harness: harness.id });
      const trust = harness.capabilities?.workspaceTrustOnStart ? [element('p', 'set-section-about default-trust', TRUST)] : [];
      loading.replaceWith(element('h4', 'set-section', 'New sessions'), ...trust, card.node);
      await card.load();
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
    this.node = element('section', 'set-card default-session');
    this.node.dataset.harness = harness.id;
    this.node.setAttribute('aria-label', harness.name);
    this.card = this.node;
    this.source = this.row('source', 'Model source', 'Where its model comes from.');
    this.model = this.row('model', 'Model');
    this.fields = Object.fromEntries(FIELDS.map(({ name, label }) => [name, this.row(name, label, NOTES[name])]));
    this.note = element('p', 'mode-note');
    this.fields.permissionMode.closest('.set-row').append(this.note);
    for (const select of [this.source, this.model, ...Object.values(this.fields)]) {
      select.addEventListener('change', () => this.save(select));
    }
  }

  row(name, label, note = null) {
    const id = `default-${this.harness.id}-${name}`.replace(/[^A-Za-z0-9_-]/g, '-');
    const { node, select } = selectRow(id, label, note);
    select.name = name;
    this.card.append(node);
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
    fillSelect(this.model, [{ value: '', label: `${this.harness.name}'s default model` },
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
      showError(row, null);
      this.page.settings.saved();
    } catch (error) {
      showError(row, errorText(error));
    }
    this.draw();
  }
}

// The folder a new session opens with: the last session's, one of the latest sessions'
// folders, or one typed in, which shows a field with Save.
class FolderRow {
  constructor(recent, kept) {
    this.onPick = () => {};
    const { node, select } = selectRow('default-folder', 'Folder', 'The folder the window fills in.');
    this.node = node;
    fillSelect(select, folderOptions(recent, kept), kept);
    const form = element('form', 'set-secret-form');
    form.hidden = true;
    const input = document.createElement('input');
    input.name = 'folder';
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.placeholder = '/path/to/the/work';
    input.setAttribute('aria-label', 'Another folder');
    const save = element('button', 'small primary', 'Save');
    save.type = 'submit';
    form.append(input, save);
    node.querySelector('.set-ctl').append(form);
    select.addEventListener('change', () => {
      form.hidden = select.value !== OTHER;
      if (!form.hidden) return input.focus();
      this.onPick(select.value);
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (input.value.trim() !== '') this.onPick(input.value.trim());
    });
  }
}

// A row with a choice of `options`, `value` chosen; `onPick` learns of each new choice.
function choiceRow(label, note, options, value) {
  const id = `default-${label.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
  const { node, select } = selectRow(id, label, note);
  const offered = options.some((option) => option.value === value);
  fillSelect(select, offered ? options : [...options, { value, label: value }], value);
  const row = { node, onPick: () => {} };
  select.addEventListener('change', () => row.onPick(select.value));
  return row;
}

function selectRow(id, label, note) {
  const node = element('div', 'set-row');
  const text = element('div', 'set-text');
  const title = element('label', 'set-label', label);
  title.htmlFor = id;
  text.append(title);
  if (note) text.append(element('p', '', note));
  const control = element('div', 'set-ctl');
  const select = document.createElement('select');
  select.id = id;
  control.append(select);
  node.append(text, control);
  return { node, select };
}

function showError(row, text) {
  let said = row.querySelector(':scope > .set-error');
  if (text === null) return said?.remove();
  if (said === null) {
    said = element('p', 'set-error');
    said.setAttribute('role', 'alert');
    row.append(said);
  }
  said.textContent = text;
}

const NOTES = {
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

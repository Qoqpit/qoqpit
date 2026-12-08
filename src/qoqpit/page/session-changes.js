// The panel that opens from the session's model and effort in the header: its model and
// reasoning effort, changed for this session only through `kernel.sessions.change`, and its
// auto-compact size, which a harness with `compactKept` also keeps for that model. A change made while the agent works waits, shown with its
// reason, and can be withdrawn; the outcome or the refusal is said under it. The header
// itself names what the harness confirmed (main-area.js). A compaction is asked for from the
// context ring beside it (context-ring.js), which shows it.

import { effortName } from './model-name.js';

export const CHANGE_TOPICS = ['kernel.sessions.changes.changed'];
export const RUNNING = ['idle', 'working', 'waiting'];
const MARGIN = 8;
const WORDS = { model: 'Model', effort: 'Effort', compact: 'Auto-compact' };

// Whether the session's header opens the panel: its harness changes a running session,
// and its agent runs.
export function changeable(session, harnesses) {
  const harness = harnesses.find(({ id }) => id === session?.harness);
  return Boolean(harness?.capabilities?.changes?.length) && RUNNING.includes(session?.state);
}

function waitingOf(options, kind) {
  return options.waiting.find((change) => change.kind === kind) ?? null;
}

// The model an effort is chosen for: one that waits to be set, else the one in use.
function chosenModel(options) {
  const id = waitingOf(options, 'model')?.value ?? options.model;
  return options.models.find((model) => model.id === id) ?? null;
}

// The panel's rows, one per kind the session can change now, each with its choices, the
// value it shows (a waiting change's, else the one in use) and whether one waits.
export function changeRows(options) {
  const model = chosenModel(options);
  const efforts = model?.efforts?.length
    ? model.efforts.map((value) => ({ value, label: effortName(value) }))
    : options.efforts;
  const applied = options.last?.outcome === 'applied' ? options.last : null;
  const inUse = {
    model: options.model,
    effort: options.effort,
    compact: applied?.kind === 'compact' ? applied.value : null,
  };
  const choices = {
    model: options.models.map(({ id, name }) => ({ value: id, label: name })),
    effort: efforts,
    compact: options.compact,
  };
  return options.kinds
    .filter((kind) => choices[kind]?.length > 0)
    .map((kind) => {
      const waiting = waitingOf(options, kind);
      const value = waiting?.value ?? inUse[kind] ?? '';
      const known = choices[kind].some((choice) => choice.value === value);
      return { kind, label: WORDS[kind], choices: choices[kind], value: known ? value : '', waiting: waiting !== null };
    });
}

// The waiting changes as the panel lists them: what, and why it still waits.
export function waitingLines(options) {
  return options.waiting.filter((change) => change.kind in WORDS).map((change) => ({
    kind: change.kind,
    text: `${WORDS[change.kind]} → ${change.label}`,
    reason: change.reason,
  }));
}

// Where the harness named `name` keeps an auto-compact size past the session.
export function keptWhere(name) {
  return `${name || 'The agent'} keeps this size for that model on this computer and account, past this session.`;
}

// What the panel says under its rows: the newest outcome, a refusal with its reason. A size
// the harness keeps past the session is not said to be for it; the note above says where.
export function outcomeLine(options) {
  const last = options.last;
  if (!last || !(last.kind in WORDS)) return null;
  if (last.outcome === 'applied') {
    const kept = last.kind === 'compact' && options.compactKept;
    return { text: `${WORDS[last.kind]} set to ${last.label}${kept ? '.' : ' for this session.'}`, failed: false };
  }
  return { text: `${WORDS[last.kind]} not set to ${last.label}: ${last.reason ?? 'the outcome is unclear'}`, failed: true };
}

export class ChangePanel {
  constructor({ kernel, root }) {
    this.kernel = kernel;
    this.button = root.querySelector('#session-model');
    this.panel = root.querySelector('#change-panel');
    this.session = null;
    this.harness = '';
    this.options = null;
    this.error = null;
    this.busy = false;
    this.reading = 0;
    this.focused = '';
    this.panel.addEventListener('focusin', (event) => (this.focused = event.target.id));
    this.button.addEventListener('click', () => (this.panel.hidden ? this.open() : this.close()));
    root.addEventListener('keydown', (event) => {
      if (event.code === 'Escape' && !this.panel.hidden) {
        event.preventDefault();
        this.close();
        this.button.focus();
      }
    });
    root.addEventListener('pointerdown', (event) => {
      if (!this.panel.hidden && !this.panel.contains(event.target) && !this.button.contains(event.target)) this.close();
    });
    kernel.on('kernel.sessions.changes.changed', (state) => this.changed(state));
  }

  // The session shown, on every drawing of it.
  show(session, harnesses) {
    const other = session?.id !== this.session?.id;
    this.session = session;
    this.harness = harnesses.find(({ id }) => id === session?.harness)?.name ?? '';
    const able = changeable(session, harnesses);
    this.button.disabled = !able;
    this.button.setAttribute('aria-expanded', String(!this.panel.hidden));
    if (other || !able) this.close();
    else if (!this.panel.hidden) this.load();
  }

  async open() {
    this.panel.hidden = false;
    this.button.setAttribute('aria-expanded', 'true');
    this.error = null;
    this.draw();
    this.place();
    await this.load();
    this.panel.querySelector('select')?.focus();
  }

  // Under the model in the header, moved left where the header is too narrow for it.
  place() {
    const bar = this.panel.offsetParent?.getBoundingClientRect();
    if (!bar) return;
    const from = this.button.getBoundingClientRect().left - bar.left;
    const room = bar.width - this.panel.offsetWidth - MARGIN;
    this.panel.style.left = `${Math.max(MARGIN, Math.min(from, room))}px`;
  }

  close() {
    this.panel.hidden = true;
    this.button.setAttribute('aria-expanded', 'false');
    this.options = null;
    this.focused = '';
  }

  async load() {
    const id = this.session?.id;
    const reading = ++this.reading;
    if (!id) return;
    try {
      const options = await this.kernel.call('kernel.sessions.changes', { id });
      if (reading !== this.reading || id !== this.session?.id || this.panel.hidden) return;
      this.options = options;
    } catch (error) {
      if (reading === this.reading) this.error = error.data?.reason ?? error.message;
    }
    this.draw();
  }

  changed(state) {
    if (this.options === null || state.id !== this.session?.id) return;
    this.options = { ...this.options, waiting: state.waiting, last: state.last };
    if (state.last?.outcome === 'applied') this.load();
    else this.draw();
  }

  async choose(kind, value) {
    await this.act(() => this.kernel.call('kernel.sessions.change', { id: this.session.id, kind, value }));
  }

  async withdraw(kind) {
    await this.act(async () => ({ state: await this.kernel.call('kernel.sessions.withdrawChange', { id: this.session.id, kind }) }));
  }

  async act(request) {
    this.busy = true;
    this.error = null;
    this.draw();
    try {
      const answer = await request();
      if (this.options !== null) this.options = { ...this.options, ...answer.state };
    } catch (error) {
      this.error = error.data?.reason ?? error.message;
    } finally {
      this.busy = false;
    }
    await this.load();
  }

  draw() {
    const options = this.options;
    const parts = [];
    if (options === null) {
      parts.push(paragraph('change-about', this.error ?? 'Reading the choices…'));
    } else if (options.kinds.length === 0) {
      parts.push(paragraph('change-about', options.reason ?? 'Nothing can be changed now.'));
    } else {
      const kept = options.compactKept && options.kinds.includes('compact');
      parts.push(paragraph('change-about', kept ? 'Model and effort change for this session only.' : 'Changes this session only.'));
      parts.push(...changeRows(options).map((row) => this.row(row)));
      if (options.modelsReason) parts.push(paragraph('change-note warning', options.modelsReason));
      if (kept) parts.push(paragraph('change-note', `Auto-compact: ${keptWhere(this.harness)}`));
      parts.push(...waitingLines(options).map((line) => this.waitingRow(line)));
      const outcome = outcomeLine(options);
      if (outcome !== null) parts.push(paragraph(`change-outcome${outcome.failed ? ' failed' : ''}`, outcome.text));
      if (this.error !== null) parts.push(paragraph('change-outcome failed', this.error));
    }
    const lost = this.panel.contains(document.activeElement) || document.activeElement === document.body;
    this.panel.setAttribute('aria-busy', String(this.busy));
    this.panel.replaceChildren(...parts);
    if (lost && this.focused) this.panel.querySelector(`#${this.focused}`)?.focus();
  }

  row({ kind, label, choices, value, waiting }) {
    const row = document.createElement('div');
    row.className = 'change-row';
    const name = document.createElement('label');
    name.textContent = label;
    name.htmlFor = `change-${kind}`;
    const select = document.createElement('select');
    select.id = `change-${kind}`;
    select.name = kind;
    select.disabled = this.busy;
    select.classList.toggle('waiting', waiting);
    if (value === '') select.append(Object.assign(new Option('Choose…', ''), { disabled: true }));
    select.append(...choices.map((choice) => new Option(choice.label, choice.value)));
    select.value = value;
    select.addEventListener('change', () => this.choose(kind, select.value));
    row.append(name, select);
    return row;
  }

  waitingRow({ kind, text, reason }) {
    const row = document.createElement('div');
    row.className = 'change-waiting';
    const words = document.createElement('div');
    words.append(paragraph('change-waiting-what', text), paragraph('change-waiting-why', reason));
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'small ghost';
    button.textContent = 'Withdraw';
    button.disabled = this.busy;
    button.addEventListener('click', () => this.withdraw(kind));
    row.append(words, button);
    return row;
  }
}

function paragraph(className, text) {
  const element = document.createElement('p');
  element.className = className;
  element.textContent = text;
  return element;
}

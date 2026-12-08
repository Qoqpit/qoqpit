// The model chip at the end of the message field's bottom row: the session's model and its
// reasoning effort as model-name.js words them (`Sonnet 5.5 · High`, the raw id in the
// tooltip), which opens the menu that changes them for this session through
// `kernel.sessions.change`: its models, each with a line on what it is for and a check on the
// one in use, its efforts as a segmented control, a change that waits while the agent works
// with its reason and Withdraw, and the outcome or the refusal. The rows and the words are
// session-changes.js's; the auto-compact size is changed from the context ring's panel.

import { icon } from './icons.js';
import { Menu } from './menu.js';
import { effortName, modelAbout, modelLine, modelName } from './model-name.js';
import { RUNNING, changeRows, outcomeLine, waitingLines } from './session-changes.js';

const OWN = ['model', 'effort'];
export const APPLIES = 'Applies to this session from the next message.';

// What the chip says: the model's name, else the harness's default, and the effort.
export function chipWords(session) {
  const id = session?.answered ?? session?.model ?? null;
  return { name: modelName(id) ?? 'Default model', effort: effortName(session?.effort) };
}

export class ModelChip {
  constructor({ kernel }) {
    this.kernel = kernel;
    this.session = null;
    this.options = null;
    this.error = null;
    this.busy = false;
    this.reading = 0;
    this.button = element('button', 'chip chip-model');
    this.button.type = 'button';
    this.button.setAttribute('aria-haspopup', 'menu');
    this.button.setAttribute('aria-expanded', 'false');
    this.name = element('b', 'chip-name');
    this.effort = element('span', 'chip-effort');
    const chev = icon('fold');
    chev.classList.add('chev');
    this.button.append(this.name, this.effort, chev);
    this.button.addEventListener('click', () => this.toggle());
    this.menu = new Menu();
    this.menu.node.classList.add('model-menu');
    kernel.on('kernel.sessions.changes.changed', (state) => this.changed(state));
  }

  // The session shown, on every drawing of it; `capabilities` are its harness's. The menu
  // opens only while its harness changes a running session and its agent runs.
  show(session, capabilities) {
    const other = session?.id !== this.session?.id;
    this.session = session;
    const { name, effort } = chipWords(session);
    const line = modelLine(session);
    this.name.textContent = name;
    this.effort.textContent = effort ? ` · ${effort}` : '';
    this.button.title = line?.title ?? '';
    this.button.classList.toggle('warning', Boolean(line?.warning));
    this.button.setAttribute('aria-label', `Model: ${name}${effort ? `, effort ${effort}` : ''}`);
    const able = Boolean(capabilities?.changes?.length) && RUNNING.includes(session?.state);
    this.button.disabled = !able;
    if (other || !able) this.close();
    else if (this.options !== null) this.draw();
  }

  close() {
    if (this.menu.open) this.menu.close(false);
    this.options = null;
  }

  toggle() {
    if (this.menu.open) {
      this.menu.close();
      return;
    }
    this.options = null;
    this.error = null;
    this.menu.show({ anchor: this.button, label: 'Model and effort of this session', items: this.items(), above: true, end: true });
    this.load();
  }

  async load() {
    const id = this.session?.id;
    const reading = ++this.reading;
    if (!id) return;
    try {
      const options = await this.kernel.call('kernel.sessions.changes', { id });
      if (reading !== this.reading || id !== this.session?.id || !this.menu.open) return;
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
    if (this.busy) return;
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
    this.menu.update(this.items());
  }

  items() {
    const options = this.options;
    if (options === null) return [{ text: this.error ?? 'Reading the choices…' }];
    const rows = changeRows(options).filter((row) => OWN.includes(row.kind));
    if (rows.length === 0) return [{ text: options.reason ?? 'Nothing can be changed now.' }];
    const items = [];
    for (const row of rows) {
      if (items.length > 0) items.push({ line: true });
      items.push({ heading: row.label });
      if (row.kind === 'model') items.push(...row.choices.map((choice) => this.modelRow(choice, row.value)));
      else items.push({ node: this.efforts(this.shown(row)) });
    }
    if (options.modelsReason) items.push({ node: paragraph('menu-text warning', options.modelsReason) });
    items.push(...waitingLines(options).filter(({ kind }) => OWN.includes(kind)).map((line) => ({ node: this.waitingRow(line) })));
    const outcome = OWN.includes(options.last?.kind) ? outcomeLine(options) : null;
    if (outcome !== null) items.push({ node: paragraph(`menu-text${outcome.failed ? ' failed' : ''}`, outcome.text) });
    if (this.error !== null) items.push({ node: paragraph('menu-text failed', this.error) });
    items.push({ text: APPLIES });
    return items;
  }

  // An effort row whose value the kernel does not know shows the effort the chip names.
  shown(row) {
    const known = row.value !== '' || !row.choices.some((choice) => choice.value === this.session.effort);
    return known ? row : { ...row, value: this.session.effort };
  }

  modelRow({ value, label }, chosen) {
    const action = () => value !== chosen && this.choose('model', value);
    return { label, description: modelAbout(value, label), current: value === chosen, stay: true, action };
  }

  // The efforts as a segmented control, the chosen one raised; dashed while a change waits.
  efforts({ choices, value, waiting }) {
    const group = element('div', 'segmented');
    group.setAttribute('role', 'radiogroup');
    group.setAttribute('aria-label', 'Effort');
    group.classList.toggle('waiting', waiting);
    for (const choice of choices) {
      const button = element('button', '', choice.label);
      button.type = 'button';
      button.setAttribute('role', 'radio');
      button.setAttribute('aria-checked', String(choice.value === value));
      button.disabled = this.busy;
      button.addEventListener('click', () => choice.value !== value && this.choose('effort', choice.value));
      group.append(button);
    }
    return group;
  }

  waitingRow({ kind, text, reason }) {
    const row = element('div', 'change-waiting');
    const words = element('div', '');
    words.append(paragraph('change-waiting-what', text), paragraph('change-waiting-why', reason));
    const button = element('button', 'small ghost', 'Withdraw');
    button.type = 'button';
    button.disabled = this.busy;
    button.addEventListener('click', () => this.withdraw(kind));
    row.append(words, button);
    return row;
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function paragraph(className, text) {
  return element('p', className, text);
}

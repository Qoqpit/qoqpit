// One setting's row in the settings window: its label with its scope, its description, its
// control and its reset. The control comes from the setting's description alone
// (settings-store.js): a switch, a segmented control for a choice of up to three, a list,
// a list of what an offered setting's method finds, a number or text field, or for a secret
// only whether it is set.

import { icon } from './icons.js';
import { control, entered, errorText, offeredOptions, scopeNote } from './settings-store.js';

export class SettingRow {
  constructor(setting, window) {
    this.key = setting.key;
    this.window = window;
    this.node = element('div', 'set-row');
    this.node.dataset.key = setting.key;
    const id = `setting-${setting.key.replace(/[^A-Za-z0-9_-]/g, '-')}`;
    this.node.append(labelled(setting, id));
    this.ctl = element('div', 'set-ctl');
    this.kind = control(setting).kind;
    this.input = this.makeInput(setting, id);
    this.resetButton = element('button', 'small ghost set-reset', this.kind === 'secret' ? 'Clear' : 'Reset');
    this.resetButton.type = 'button';
    this.resetButton.title = this.kind === 'secret' ? `Clear ${setting.label}` : `Reset ${setting.label} to its default`;
    this.resetButton.addEventListener('click', () => this.window.reset(this));
    this.ctl.append(this.resetButton);
    this.node.append(this.ctl);
    this.update(setting);
  }

  makeInput(setting, id) {
    if (this.kind === 'secret') return this.makeSecret(setting, id);
    if (this.kind === 'offered') return this.makeOffered(setting, id);
    const shown = control(setting);
    if (shown.kind === 'choice' && shown.segmented) return this.makeSegments(shown, id);
    let input;
    if (shown.kind === 'choice') {
      input = document.createElement('select');
      input.append(...shown.options.map((option) => new Option(option.label, option.index)));
    } else {
      input = document.createElement('input');
      input.type = { switch: 'checkbox', number: 'number', text: 'text' }[shown.kind];
      input.autocomplete = 'off';
    }
    if (shown.kind === 'switch') {
      input.className = 'switch';
      input.setAttribute('role', 'switch');
    }
    if (shown.kind === 'number') {
      input.classList.add('num');
      if (shown.min !== null) input.min = String(shown.min);
      if (shown.max !== null) input.max = String(shown.max);
      input.step = shown.step;
    }
    input.id = id;
    input.addEventListener('change', () => {
      const held = input.type === 'checkbox' ? input.checked : input.value;
      this.window.write(this, entered(this.window.store.get(this.key), held));
    });
    this.ctl.append(input);
    return input;
  }

  // A choice of up to three as one segment each, the chosen one raised; the arrow keys move
  // the choice as in any group of radio buttons.
  makeSegments(shown, id) {
    const group = element('div', 'segmented');
    group.setAttribute('role', 'radiogroup');
    group.setAttribute('aria-labelledby', `${id}-label`);
    group.id = id;
    const choose = (index) => this.window.write(this, entered(this.window.store.get(this.key), index));
    for (const option of shown.options) {
      const segment = element('button', '', option.label);
      segment.type = 'button';
      segment.setAttribute('role', 'radio');
      segment.dataset.index = option.index;
      segment.addEventListener('click', () => choose(option.index));
      group.append(segment);
    }
    group.addEventListener('keydown', (event) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      if (step === undefined) return;
      event.preventDefault();
      const segments = [...group.children];
      const next = segments[(segments.indexOf(document.activeElement) + step + segments.length) % segments.length];
      next.focus();
      choose(next.dataset.index);
    });
    this.ctl.append(group);
    return group;
  }

  // A string chosen from what its method finds now, such as the images installed: a list
  // of them, read each time the row is drawn, which keeps the current value.
  makeOffered(setting, id) {
    const input = document.createElement('select');
    input.id = id;
    this.offered = null;
    input.addEventListener('change', () => this.window.write(this, input.value));
    this.ctl.append(input);
    this.window.store.kernel.call(setting.offered).then(
      ({ values, reason }) => this.found(values, reason ?? null),
      (error) => this.found([], errorText(error)),
    );
    return input;
  }

  // What the setting's method found; with nothing found and a reason, what is installed is
  // unknown, so the value in use is shown as it is, not as missing.
  found(values, reason) {
    this.offered = reason !== null && values.length === 0 ? null : values;
    showError(this.node, reason);
    const setting = this.window.store.get(this.key);
    if (setting !== null) this.update(setting);
  }

  // A secret shows only whether it is set; a new value is typed in a field shown on
  // demand, and the field is emptied as soon as it is sent.
  makeSecret(setting, id) {
    this.state = element('span', 'set-secret');
    this.replace = element('button', 'small ghost', 'Replace');
    this.replace.type = 'button';
    const form = element('form', 'set-secret-form');
    form.hidden = true;
    const input = document.createElement('input');
    input.type = 'password';
    input.id = id;
    input.autocomplete = 'new-password';
    input.setAttribute('aria-label', `New ${setting.label}`);
    const save = element('button', 'small primary', 'Save');
    save.type = 'submit';
    const cancel = element('button', 'small ghost', 'Cancel');
    cancel.type = 'button';
    form.append(input, save, cancel);
    const close = () => { input.value = ''; form.hidden = true; this.replace.hidden = false; };
    this.replace.addEventListener('click', () => { form.hidden = false; this.replace.hidden = true; input.focus(); });
    cancel.addEventListener('click', close);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const value = input.value;
      close();
      this.window.write(this, value);
    });
    this.ctl.append(this.state, this.replace, form);
    return input;
  }

  update(setting) {
    const shown = control(setting);
    this.resetButton.hidden = !setting.isSet;
    if (shown.kind === 'secret') {
      this.state.textContent = setting.isSet ? 'Set' : 'Not set';
      this.replace.textContent = setting.isSet ? 'Replace' : 'Set';
    } else if (shown.kind === 'switch') {
      this.input.checked = shown.checked;
    } else if (shown.kind === 'choice' && shown.segmented) {
      for (const segment of this.input.children) {
        const chosen = segment.dataset.index === shown.chosen;
        segment.setAttribute('aria-checked', String(chosen));
        segment.tabIndex = chosen || (shown.chosen === '-1' && segment === this.input.firstChild) ? 0 : -1;
      }
    } else if (shown.kind === 'choice') {
      this.input.value = shown.chosen;
    } else if (shown.kind === 'offered') {
      const options = offeredOptions(this.offered, shown.value);
      this.input.replaceChildren(...options.map(({ value, label }) => new Option(label, value)));
      this.input.value = shown.value;
    } else {
      this.input.value = shown.value;
    }
  }

  showError(text) {
    showError(this.node, text);
  }
}

// The text of a setting's row: its label, with the device badge beside it, and its
// description under it.
export function labelled(setting, id) {
  const text = element('div', 'set-text');
  const line = element('div', 'set-label-line');
  const label = element('label', 'set-label', setting.label);
  label.htmlFor = id;
  label.id = `${id}-label`;
  line.append(label);
  const scope = scopeNote(setting);
  if (scope !== null) line.append(element('span', 'set-scope', scope));
  text.append(line);
  if (setting.description) text.append(element('p', '', setting.description));
  return text;
}

// Say why under `node`, or take the reason away with null.
export function showError(node, text) {
  let note = node.querySelector(':scope > .set-error');
  if (text === null) {
    note?.remove();
    return;
  }
  if (note === null) {
    note = element('p', 'set-error');
    note.setAttribute('role', 'alert');
    node.append(note);
  }
  note.textContent = text;
}

// A problem as a tinted row: what is wrong in bold, why under it.
export function problemRow({ title, reason }, reasonClass = '') {
  const row = element('div', 'set-problem');
  const words = element('div', 'set-problem-text');
  words.append(element('p', 'set-problem-title', title));
  if (reason) words.append(element('p', `set-problem-reason ${reasonClass}`.trim(), reason));
  row.append(icon('warning'), words);
  return row;
}

export function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

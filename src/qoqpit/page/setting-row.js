// One setting's row in the settings window: its label with its scope, its description, its
// control and its reset. The control comes from the setting's description alone
// (settings-store.js): a switch, a segmented control for a choice of up to three, a list,
// a list of what an offered setting's method finds (ticks for an offered list), a number or
// text field, or for a secret only whether it is set. An offered setting that is also typed
// (`typed`) ends its list, or its ticks, with Other…, which opens a field in the same row to
// type another value. A setting with a check has a button that runs it and says what it
// found.

import { icon } from './icons.js';
import { OTHER, control, entered, errorText, offeredOptions, scopeNote, tickedOptions } from './settings-store.js';

export class SettingRow {
  constructor(setting, window) {
    this.key = setting.key;
    this.window = window;
    this.typed = Boolean(setting.typed);
    this.node = element('div', 'set-row');
    this.node.dataset.key = setting.key;
    const id = `setting-${setting.key.replace(/[^A-Za-z0-9_-]/g, '-')}`;
    this.node.append(labelled(setting, id));
    this.ctl = element('div', 'set-ctl');
    this.kind = control(setting).kind;
    this.input = this.makeInput(setting, id);
    if (setting.checker) this.makeCheck(setting);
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
    if (this.kind === 'offered' || this.kind === 'many') return this.makeOffered(setting, id);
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
  // of them, read each time the row is drawn, which keeps the current value. A typed one
  // types another value in a field under the list, opened by Other….
  makeOffered(setting, id) {
    const input = this.kind === 'many' ? element('div', 'set-many') : document.createElement('select');
    input.id = id;
    this.offered = null;
    this.typing = false;
    if (this.kind === 'many') {
      input.setAttribute('role', 'group');
      input.setAttribute('aria-labelledby', `${id}-label`);
      input.addEventListener('change', (event) => {
        if (event.target.type !== 'checkbox') return;
        const ticked = [...input.querySelectorAll('.set-tick input:checked')].map((box) => box.value);
        this.window.write(this, JSON.stringify(ticked));
      });
      if (this.typed) this.adder = this.makeAdder(setting);
      this.ctl.append(input);
    } else {
      const choice = element('div', 'set-offered');
      choice.append(input);
      input.addEventListener('change', () => {
        this.typing = input.value === OTHER;
        if (!this.typing) {
          this.other.hidden = true;
          this.window.write(this, input.value);
          return;
        }
        this.other.hidden = false;
        this.other.focus();
      });
      if (this.typed) this.other = this.makeOther(setting, choice);
      this.ctl.append(choice);
    }
    this.method = setting.offered;
    this.reread();
    return input;
  }

  // The field Other… opens under the list, which stores what is typed in it.
  makeOther(setting, choice) {
    const field = document.createElement('input');
    field.type = 'text';
    field.className = 'set-other';
    field.autocomplete = 'off';
    field.spellcheck = false;
    field.hidden = true;
    field.placeholder = 'Type a value';
    field.setAttribute('aria-label', `${setting.label}, typed`);
    field.addEventListener('change', () => {
      const value = field.value.trim();
      if (value === '') return;
      this.typing = false;
      this.window.write(this, value);
    });
    choice.append(field);
    return field;
  }

  // Other… after an offered list's ticks: a field that adds one value typed by hand, ticked.
  makeAdder(setting) {
    const adder = element('div', 'set-adder');
    const open = element('button', 'small ghost set-add-other', 'Other…');
    open.type = 'button';
    const form = element('form', 'set-other-form');
    form.hidden = true;
    const field = document.createElement('input');
    field.type = 'text';
    field.className = 'set-other';
    field.autocomplete = 'off';
    field.spellcheck = false;
    field.placeholder = 'Type a value';
    field.setAttribute('aria-label', `${setting.label}, typed`);
    const add = element('button', 'small', 'Add');
    add.type = 'submit';
    const cancel = element('button', 'small ghost', 'Cancel');
    cancel.type = 'button';
    form.append(field, add, cancel);
    const close = () => { field.value = ''; form.hidden = true; open.hidden = false; this.typing = false; };
    open.addEventListener('click', () => { form.hidden = false; open.hidden = true; this.typing = true; field.focus(); });
    cancel.addEventListener('click', close);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const value = field.value.trim();
      if (value === '') return;
      const ticked = tickedOptions(this.offered, this.window.store.get(this.key)?.value, true).filter((each) => each.ticked).map((each) => each.value);
      close();
      this.window.write(this, JSON.stringify(ticked.includes(value) ? ticked : [...ticked, value]));
    });
    adder.append(open, form);
    return adder;
  }

  // Read what the setting's method finds again, as when another setting it depends on,
  // such as the kind of an endpoint, changed.
  reread() {
    this.window.store.kernel.call(this.method).then(
      ({ values, reason, unfinished }) => this.found(values, reason ?? null, unfinished === true),
      (error) => this.found([], errorText(error), false),
    );
  }

  // What the setting's method found; with nothing found and a reason, what is installed is
  // unknown, so the value in use is shown as it is, not as missing. A reason of a setting
  // its owner has not finished is what it still needs, a quiet line, not an error.
  found(values, reason, unfinished) {
    this.offered = reason !== null && values.length === 0 ? null : values;
    showError(this.node, unfinished ? null : reason);
    showNeed(this.node, unfinished ? reason : null);
    const setting = this.window.store.get(this.key);
    if (setting !== null) this.update(setting);
  }

  // A button named by the setting that runs its check (`checker`) and says what it found
  // under the row, in plain words.
  makeCheck(setting) {
    const button = element('button', 'small set-check-button', setting.checkerLabel);
    button.type = 'button';
    button.addEventListener('click', async () => {
      button.disabled = true;
      this.showCheck(null, `${setting.checkerLabel}…`);
      try {
        const { ok, text } = await this.window.store.kernel.call(setting.checker);
        this.showCheck(ok, text);
      } catch (error) {
        this.showCheck(false, errorText(error));
      } finally {
        button.disabled = false;
      }
    });
    this.ctl.append(button);
  }

  showCheck(ok, text) {
    let note = this.node.querySelector(':scope > .set-check');
    if (note === null) {
      note = element('p', 'set-check');
      note.setAttribute('role', 'status');
      this.node.append(note);
    }
    note.dataset.state = ok === null ? 'checking' : ok ? 'ok' : 'failed';
    note.replaceChildren(...(ok === null ? [] : [icon(ok ? 'check' : 'warning')]), element('span', '', text));
  }

  // A secret shows only whether it is set; a new value is typed in a field shown on
  // demand, with Show to read it while typing, and the field is emptied as soon as it is
  // sent.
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
    const show = element('button', 'small ghost set-show', 'Show');
    show.type = 'button';
    show.setAttribute('aria-pressed', 'false');
    const reveal = (shown) => {
      input.type = shown ? 'text' : 'password';
      show.textContent = shown ? 'Hide' : 'Show';
      show.setAttribute('aria-pressed', String(shown));
    };
    show.addEventListener('click', () => { reveal(input.type === 'password'); input.focus(); });
    const save = element('button', 'small primary', 'Save');
    save.type = 'submit';
    const cancel = element('button', 'small ghost', 'Cancel');
    cancel.type = 'button';
    form.append(input, show, save, cancel);
    const close = () => { input.value = ''; reveal(false); form.hidden = true; this.replace.hidden = false; };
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
      const { options, chosen, other } = offeredOptions(this.offered, shown.value, this.typed);
      this.input.replaceChildren(...options.map(({ value, label }) => new Option(label, value)));
      // A field opened by Other… stays open, with what is typed in it, until it is stored.
      this.input.value = this.typing ? OTHER : chosen;
      if (this.other && !this.typing) {
        this.other.hidden = other === null;
        this.other.value = other ?? '';
      }
    } else if (shown.kind === 'many') {
      const ticks = tickedOptions(this.offered, shown.value, this.typed).map((option) => tick(option));
      this.input.replaceChildren(...ticks, ...(this.adder ? [this.adder] : []));
    } else {
      this.input.value = shown.value;
    }
  }

  showError(text) {
    showError(this.node, text);
  }
}

// One value of an offered list: its box, its mark where it has one, and its label.
function tick({ value, label, mark, ticked }) {
  const line = element('label', 'set-tick');
  const box = document.createElement('input');
  box.type = 'checkbox';
  box.value = value;
  box.checked = ticked;
  line.append(box, ...(mark ? [markIcon(mark)] : []), element('span', '', label));
  return line;
}

// A drawn mark, such as a harness's logo, in the colour of an icon.
export function markIcon(url) {
  const mark = element('span', 'set-mark');
  mark.setAttribute('aria-hidden', 'true');
  mark.style.maskImage = `url(${JSON.stringify(url)})`;
  return mark;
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
  showUnder(node, 'set-error', 'alert', text);
}

// Say quietly under `node` what it needs before it can offer anything, or take it away.
function showNeed(node, text) {
  showUnder(node, 'set-need', 'status', text);
}

function showUnder(node, className, role, text) {
  let note = node.querySelector(`:scope > .${className}`);
  if (text === null) {
    note?.remove();
    return;
  }
  if (note === null) {
    note = element('p', className);
    note.setAttribute('role', role);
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

// A setting that holds a JSON list (`items` in its description), drawn as rows instead of
// as text: a head with its label and description, a row per item with what it holds, Edit
// and Remove, and Add at the foot. Edit and Add open the item's fields in its place; Save
// stores the whole list at once, and a refusal keeps the stored list and says why.

import { icon } from './icons.js';
import { itemProblem, itemSummary, placeOf, readItems, writeItems } from './setting-items.js';
import { element, labelled, showError } from './setting-row.js';

export class SettingList {
  // `places()` gives the places the kernel lists, to name the one each item gives.
  constructor(setting, window, places = () => []) {
    this.key = setting.key;
    this.window = window;
    this.places = places;
    this.editing = null;
    this.node = element('div', 'set-list');
    this.node.dataset.key = setting.key;
    this.head = element('div', 'set-row set-list-head');
    this.head.dataset.key = setting.key;
    const id = `setting-${setting.key.replace(/[^A-Za-z0-9_-]/g, '-')}`;
    this.ctl = element('div', 'set-ctl');
    this.resetButton = element('button', 'small ghost set-reset', 'Reset');
    this.resetButton.type = 'button';
    this.resetButton.title = `Reset ${setting.label} to its default`;
    this.resetButton.addEventListener('click', () => this.window.reset(this));
    this.ctl.append(this.resetButton);
    this.head.append(labelled(setting, id), this.ctl);
    this.rows = element('div', 'set-list-rows');
    this.foot = element('div', 'set-card-foot');
    this.add = element('button', 'small set-add', `Add ${article(setting.items.item)}`);
    this.add.type = 'button';
    this.add.prepend(icon('plus'));
    this.add.addEventListener('click', () => this.startAdding());
    this.foot.append(this.add);
    this.node.append(this.head, this.rows, this.foot);
    this.update(setting);
  }

  get setting() {
    return this.window.store.get(this.key);
  }

  // Draw the stored list again, unless the fields of an item are open and the list did not
  // change, as after a refusal, which leaves them as typed.
  update(setting) {
    if (this.editing !== null && setting.value === this.drawn) return;
    this.draw(setting);
  }

  draw(setting) {
    this.drawn = setting.value;
    this.resetButton.hidden = !setting.isSet;
    const { items, error } = readItems(setting);
    this.items = items;
    this.editing = null;
    this.foot.hidden = error !== null;
    if (error !== null) {
      this.rows.replaceChildren(element('p', 'set-list-empty', `${error} Reset it to edit the list here.`));
      return;
    }
    this.rows.replaceChildren(...items.map((item, index) => this.row(item, index)));
    if (items.length === 0) this.rows.append(element('p', 'set-list-empty', `No ${plural(setting.items.item)} yet.`));
  }

  row(item, index) {
    const form = this.setting.items;
    const { title, detail } = itemSummary(form, item);
    const row = element('div', 'set-row set-entry');
    row.dataset.index = String(index);
    const text = element('div', 'set-text');
    text.append(element('span', form.shape === 'strings' ? 'set-label set-mono' : 'set-label', title));
    const place = this.places().find((each) => each.id === placeOf(form, item));
    const said = [place?.name !== title ? place?.name : null, detail].filter(Boolean).join(' · ');
    if (said) text.append(element('p', '', said));
    const actions = element('div', 'set-actions');
    if (form.shape !== 'strings') actions.append(iconButton('pen', `Edit ${title}`, () => this.edit(index)));
    actions.append(iconButton('remove', `Remove ${title}`, () => this.remove(index)));
    row.append(text, actions);
    return row;
  }

  startAdding() {
    this.edit(null);
  }

  // The item's fields in its row, or at the end for a new one.
  edit(index) {
    this.draw(this.setting);
    const form = this.setting.items;
    const item = index === null ? {} : this.items[index];
    const editor = element('form', 'set-row set-editor');
    const fields = element('div', 'set-fields');
    for (const field of form.fields) {
      const label = element('label', 'field');
      const input = document.createElement('input');
      input.name = field.name;
      input.value = item[field.name] ?? '';
      input.placeholder = field.example;
      input.autocomplete = 'off';
      input.spellcheck = false;
      if (field.number) input.inputMode = 'decimal';
      label.append(element('span', '', field.optional ? `${field.label} (optional)` : field.label), input);
      fields.append(label);
    }
    const buttons = element('div', 'set-editor-buttons');
    const save = element('button', 'small primary', index === null ? `Add ${form.item}` : 'Save');
    save.type = 'submit';
    const cancel = element('button', 'small ghost', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => this.draw(this.setting));
    buttons.append(save, cancel);
    editor.append(fields, buttons);
    editor.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      this.draw(this.setting);
    });
    editor.addEventListener('submit', (event) => {
      event.preventDefault();
      const entered = Object.fromEntries(form.fields.map((field) => [field.name, editor.elements[field.name].value.trim()]));
      const others = this.items.filter((_, at) => at !== index);
      const problem = itemProblem(form, entered, others);
      if (problem !== null) {
        showError(editor, problem);
        return;
      }
      const items = [...this.items];
      if (index === null) items.push(entered);
      else items[index] = entered;
      this.store(items);
    });
    if (index === null) {
      this.rows.querySelector('.set-list-empty')?.remove();
      this.rows.append(editor);
      this.foot.hidden = true;
    } else {
      this.rows.children[index].replaceWith(editor);
    }
    this.editing = index ?? -1;
    editor.elements[0].focus();
  }

  remove(index) {
    this.store(this.items.filter((_, at) => at !== index));
  }

  store(items) {
    return this.window.write(this, writeItems(this.setting, items));
  }

  showError(text) {
    showError(this.rows.querySelector('.set-editor') ?? this.node, text);
  }
}

function iconButton(name, label, onClick) {
  const button = element('button', 'icon');
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.append(icon(name));
  button.addEventListener('click', onClick);
  return button;
}

function plural(noun) {
  return /[^aeiou]y$/i.test(noun) ? `${noun.slice(0, -1)}ies` : `${noun}s`;
}

function article(noun) {
  return `${/^[aeiou]/i.test(noun) ? 'an' : 'a'} ${noun}`;
}

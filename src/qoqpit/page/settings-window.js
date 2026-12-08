// The settings window: pages on the left, the chosen page on the right. The kernel's page
// and each plugin's are drawn from the settings' descriptions (settings-store.js); other
// parts add pages of their own with `addPage`. Every change is stored at once: a quiet
// "Saved" shows by the title, and a refused value keeps the stored one and says why under
// its row.

import { icon } from './icons.js';
import { KERNEL_PAGE, control, entered, errorText, scopeNote } from './settings-store.js';

const SAVED_FOR = 1600;

export class SettingsWindow {
  constructor({ store, root, opener }) {
    this.store = store;
    this.dialog = root.querySelector('#settings');
    this.nav = this.dialog.querySelector('#settings-nav');
    this.title = this.dialog.querySelector('#settings-page-title');
    this.note = this.dialog.querySelector('#settings-saved');
    this.body = this.dialog.querySelector('#settings-body');
    this.own = [];
    this.shown = KERNEL_PAGE;
    this.rows = new Map();
    this.savedTimer = 0;
    const close = this.dialog.querySelector('#settings-close');
    close.append(icon('close'));
    close.addEventListener('click', () => this.dialog.close());
    opener.prepend(icon('settings'));
    opener.addEventListener('click', () => this.open());
    store.onChange((key) => this.changed(key));
  }

  // A page drawn by its owner, listed above the plugins' pages: `render(container)` is
  // called with the emptied page body each time the page is shown or refreshed.
  addPage({ id, label, icon: iconName, render }) {
    this.own.push({ id, label, icon: iconName, render });
    if (this.dialog.open) this.draw();
  }

  // The ids of every page the window lists, and whether it lists `id`.
  pageIds() {
    return this.groups().flatMap((group) => group.items.map((item) => item.id));
  }

  has(id) {
    return this.pageIds().includes(id);
  }

  open(id = this.shown) {
    this.shown = id;
    if (!this.dialog.open) this.dialog.showModal();
    this.draw();
  }

  // Draw the page `id` again, when it is the one shown.
  refresh(id) {
    if (this.dialog.open && this.shown === id) this.drawPage();
  }

  changed(key) {
    if (!this.dialog.open) return;
    const row = key === null ? null : this.rows.get(key);
    if (row !== undefined && row !== null) row.update(this.store.get(key));
    else if (key === null) this.draw();
  }

  groups() {
    const pages = this.store.pages();
    const kernel = pages.filter((page) => page.id === KERNEL_PAGE);
    const plugins = pages.filter((page) => page.id !== KERNEL_PAGE);
    return [
      { label: 'Qoqpit', items: [...kernel.map((page) => ({ ...page, icon: 'settings' })), ...this.own] },
      { label: 'Plugins', items: plugins.map((page) => ({ ...page, icon: 'plugin' })) },
    ].filter((group) => group.items.length > 0);
  }

  draw() {
    const groups = this.groups();
    const items = groups.flatMap((group) => group.items);
    if (!items.some((item) => item.id === this.shown) && this.store.loaded) {
      this.shown = items[0]?.id ?? KERNEL_PAGE;
    }
    this.nav.replaceChildren(...groups.map((group) => {
      const box = element('div', 'set-group');
      box.append(element('div', 'set-group-label', group.label), ...group.items.map((item) => this.navItem(item)));
      return box;
    }));
    this.drawPage();
  }

  navItem(item) {
    const button = element('button', 'set-item');
    button.type = 'button';
    button.dataset.page = item.id;
    if (item.id === this.shown) button.setAttribute('aria-current', 'page');
    button.append(icon(item.icon), element('span', '', item.label));
    button.addEventListener('click', () => this.open(item.id));
    return button;
  }

  drawPage() {
    this.rows = new Map();
    this.body.replaceChildren();
    const own = this.own.find((page) => page.id === this.shown);
    if (own !== undefined) {
      this.title.textContent = own.label;
      own.render(this.body);
      return;
    }
    const page = this.store.pages().find((candidate) => candidate.id === this.shown);
    this.title.textContent = page?.label ?? 'Settings';
    if (page === undefined) {
      this.body.append(element('p', 'set-empty', this.store.loaded ? 'Nothing to set here.' : 'Loading…'));
      return;
    }
    const card = element('div', 'set-card');
    for (const setting of page.settings) {
      const row = new SettingRow(setting, this);
      this.rows.set(setting.key, row);
      card.append(row.node);
    }
    this.body.append(card);
  }

  // A card of the rows of the settings `keys`, drawn from their descriptions as on the
  // generated pages, for a page added with `addPage` to hold; a key not declared is left out.
  settingRows(keys) {
    const card = element('div', 'set-card');
    for (const setting of keys.map((key) => this.store.get(key)).filter((setting) => setting !== null)) {
      const row = new SettingRow(setting, this);
      this.rows.set(setting.key, row);
      card.append(row.node);
    }
    return card;
  }

  saved() {
    this.note.textContent = 'Saved';
    this.note.classList.add('on');
    clearTimeout(this.savedTimer);
    this.savedTimer = setTimeout(() => this.note.classList.remove('on'), SAVED_FOR);
  }

  // Store what `request` returns; a refusal keeps the stored value and says why.
  async keep(row, request) {
    try {
      this.store.put(await request());
      row.showError(null);
      this.saved();
    } catch (error) {
      row.showError(errorText(error));
      row.update(this.store.get(row.key));
    }
  }

  write(row, value) {
    return this.keep(row, () => this.store.write(row.key, value));
  }

  reset(row) {
    return this.keep(row, () => this.store.reset(row.key));
  }
}

// One setting's row: its label, description and scope, its control, and its reset.
class SettingRow {
  constructor(setting, window) {
    this.key = setting.key;
    this.window = window;
    this.node = element('div', 'set-row');
    this.node.dataset.key = setting.key;
    const id = `setting-${setting.key.replace(/[^A-Za-z0-9_-]/g, '-')}`;
    const text = element('div', 'set-text');
    const label = element('label', 'set-label', setting.label);
    label.htmlFor = id;
    text.append(label);
    if (setting.description) text.append(element('p', '', setting.description));
    const scope = scopeNote(setting);
    if (scope !== null) text.append(element('span', 'set-scope', scope));
    this.ctl = element('div', 'set-ctl');
    this.kind = control(setting).kind;
    this.input = this.makeInput(setting, id);
    this.resetButton = element('button', 'small ghost set-reset', this.kind === 'secret' ? 'Clear' : 'Reset');
    this.resetButton.type = 'button';
    this.resetButton.title = this.kind === 'secret' ? `Clear ${setting.label}` : `Reset ${setting.label} to its default`;
    this.resetButton.addEventListener('click', () => this.window.reset(this));
    this.ctl.append(this.resetButton);
    this.node.append(text, this.ctl);
    this.update(setting);
  }

  makeInput(setting, id) {
    if (this.kind === 'secret') return this.makeSecret(setting, id);
    const shown = control(setting);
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
    } else if (shown.kind === 'choice') {
      this.input.value = shown.chosen;
    } else {
      this.input.value = shown.value;
    }
  }

  showError(text) {
    let note = this.node.querySelector(':scope > .set-error');
    if (text === null) {
      note?.remove();
      return;
    }
    if (note === null) {
      note = element('p', 'set-error');
      note.setAttribute('role', 'alert');
      this.node.append(note);
    }
    note.textContent = text;
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

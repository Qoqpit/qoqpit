// Open a file… in the Files panel (files.js): a field under the panel's head that finds a
// file of the session's folder by words of its path, as the cockpit's does, and opens it in
// the panel. The files are read through `kernel.sessions.files.list` a level at a time the
// first time the field is used, again once the reading is older than a while or the panel
// is refreshed, without what the repository ignores (`allFiles` of files-model.js). The
// found files show in a list over the tree, ↑ and ↓ move in it, Enter opens and Esc clears;
// its key (shortcut-keys.js) opens the panel and puts the keyboard here.

import { allFiles, foundFiles, nameOf, parentOf } from './files-model.js';
import { icon } from './icons.js';
import { hint, keysText } from './shortcut-keys.js';

const LIST = 'kernel.sessions.files.list';
// How long the files read are used before they are read again, in milliseconds.
const FRESH = 30000;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export class FileSearch {
  // `session()` is the session shown, `open(path)` opens a file in the panel and
  // `describe(error)` words the kernel's refusal.
  constructor({ kernel, session, open, describe }) {
    this.kernel = kernel;
    this.session = session;
    this.opened = open;
    this.describe = describe;
    this.reading = null;
    this.found = [];
    this.active = 0;
    this.node = this.build();
  }

  build() {
    const box = element('div', 'files-search');
    const field = element('label', 'files-search-field');
    this.field = field;
    this.input = element('input');
    this.input.type = 'text';
    this.input.placeholder = 'Open a file…';
    this.input.autocomplete = 'off';
    this.input.spellcheck = false;
    this.input.setAttribute('role', 'combobox');
    this.input.setAttribute('aria-label', 'Open a file of the session\'s folder');
    this.input.setAttribute('aria-autocomplete', 'list');
    this.input.setAttribute('aria-controls', 'files-found');
    this.input.setAttribute('aria-expanded', 'false');
    this.key = element('kbd', 'files-search-key');
    this.key.setAttribute('aria-hidden', 'true');
    field.append(icon('search'), this.input, this.key);
    this.list = element('ul', 'files-found');
    this.list.id = 'files-found';
    this.list.setAttribute('role', 'listbox');
    this.list.setAttribute('aria-label', 'Files found');
    this.list.hidden = true;
    this.list.addEventListener('mousedown', (event) => event.preventDefault());
    this.list.addEventListener('click', (event) => {
      const option = event.target.closest('[role="option"]');
      if (option) this.pick(option.dataset.path);
    });
    this.input.addEventListener('focus', () => this.use());
    this.input.addEventListener('input', () => {
      this.active = 0;
      this.draw();
    });
    this.input.addEventListener('keydown', (event) => this.keyDown(event));
    this.input.addEventListener('blur', () => this.close());
    box.append(field, this.list);
    this.label();
    return box;
  }

  // The key in the field and in its tooltip, drawn again once the keyboard's layout is known.
  label() {
    this.key.textContent = keysText('files');
    hint(this.input, 'Open a file', 'files');
  }

  focus() {
    this.input.focus();
    this.input.select();
  }

  // Forget the files read: the session changed, or the panel was refreshed.
  reset() {
    this.reading = null;
    this.input.value = '';
    this.close();
  }

  // Read the files, unless a recent reading of this session's is there or under way.
  use() {
    const session = this.session();
    if (session === null) return;
    const { reading } = this;
    if (reading !== null && reading.id === session.id && (reading.files === null || Date.now() - reading.at < FRESH)) return;
    const next = { id: session.id, at: Date.now(), files: null, partial: false, error: null };
    this.reading = next;
    allFiles((folders) => this.kernel.call(LIST, { id: session.id, folders })).then(
      ({ files, partial }) => Object.assign(next, { files, partial }),
      (error) => Object.assign(next, { files: [], error: this.describe(error) }),
    ).finally(() => {
      next.at = Date.now();
      if (this.reading === next) this.draw();
    });
    this.draw();
  }

  draw() {
    const typed = this.input.value.trim();
    const reading = this.reading;
    if (typed === '' || reading === null || document.activeElement !== this.input) {
      this.close();
      return;
    }
    this.found = reading.files === null ? [] : foundFiles(reading.files, typed);
    this.active = Math.min(this.active, Math.max(0, this.found.length - 1));
    const rows = this.found.map((path, index) => this.option(path, index));
    if (reading.files === null) rows.push(element('li', 'files-found-note', 'Reading the folders…'));
    else if (reading.error !== null) rows.push(element('li', 'files-found-note error', reading.error));
    else if (this.found.length === 0) rows.push(element('li', 'files-found-note', 'No file matches'));
    if (reading.partial) rows.push(element('li', 'files-found-note', 'Not every folder was searched'));
    this.list.replaceChildren(...rows);
    this.list.hidden = false;
    this.input.setAttribute('aria-expanded', String(this.found.length > 0));
    if (this.found.length > 0) {
      this.input.setAttribute('aria-activedescendant', `files-found-${this.active}`);
      this.list.children[this.active].scrollIntoView({ block: 'nearest' });
    } else {
      this.input.removeAttribute('aria-activedescendant');
    }
  }

  option(path, index) {
    const row = element('li', 'files-found-row');
    row.id = `files-found-${index}`;
    row.dataset.path = path;
    row.title = path;
    row.setAttribute('role', 'option');
    row.setAttribute('aria-selected', String(index === this.active));
    row.append(icon('file'), element('span', 'files-found-name', nameOf(path)), element('span', 'files-found-folder', parentOf(path)));
    return row;
  }

  close() {
    this.list.hidden = true;
    this.list.replaceChildren();
    this.found = [];
    this.input.setAttribute('aria-expanded', 'false');
    this.input.removeAttribute('aria-activedescendant');
  }

  keyDown(event) {
    const count = this.found.length;
    if ((event.code === 'ArrowDown' || event.code === 'ArrowUp') && count > 0) {
      this.active = (this.active + (event.code === 'ArrowDown' ? 1 : -1) + count) % count;
      this.draw();
    } else if (event.code === 'Enter' && count > 0) {
      this.pick(this.found[this.active]);
    } else if (event.code === 'Escape' && this.input.value !== '') {
      this.input.value = '';
      this.close();
    } else {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
  }

  pick(path) {
    this.input.value = '';
    this.close();
    this.opened(path);
  }
}

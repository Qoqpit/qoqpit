// The list of every note, shown in the sidebar in place of the sessions by its Notes entry:
// a search over titles and holders' names, the kernel's groups of notes, which fold, are
// renamed, moved and dissolved, and a row for each note with its title, the marks of the
// sessions that hold it, when it changed and who wrote it, and a mark while it has a
// version the person has not had open. A note is put into a group by dragging it or from
// its row's menu, which a right click opens too. A click opens the note by itself in the
// main area (note-page.js). The logic is in note-list-model.js.

import { icon } from './icons.js';
import { NoteDrag } from './note-drag.js';
import { arrange, changedLine, groupOf, searched, shownUnits, stepped } from './note-list-model.js';
import { Menu, nameField } from './note-menu.js';
import { readSeen, unseen } from './note-model.js';
import { NotePage, holderMark, liveHolders } from './note-page.js';
import { NOTES_DRAWN } from './notes.js';
import { errorText } from './sidebar.js';

const SHOWN = 'qoqpit.noteList';
const MOST_MARKS = 3;
const MINUTE = 60000;

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(name, label, action) {
  const control = element('button', 'icon');
  control.type = 'button';
  control.title = label;
  control.setAttribute('aria-label', label);
  control.append(icon(name));
  control.addEventListener('click', (event) => {
    event.stopPropagation();
    action(control);
  });
  return control;
}

export class NoteList {
  // `sessions` has get(id), all() and names(), as the sidebar knows them.
  constructor({ kernel, root, storage, notes, sessions, main, openBeside, closeScreens }) {
    Object.assign(this, { kernel, root, storage, notes, sessions });
    this.aside = root.querySelector('.sidebar');
    this.entry = root.querySelector('#open-notes');
    this.section = root.querySelector('#note-list');
    this.groups = [];
    this.naming = null;
    this.draft = null;
    this.editing = null;
    this.menu = new Menu(document.body);
    this.page = new NotePage({ kernel, main, root, storage, notes, sessions, menu: this.menu, openBeside, closeScreens, closed: () => this.draw() });
    this.build();
    this.restored = storage.getItem(SHOWN);
    kernel.on('kernel.noteGroups.changed', ({ groups }) => this.keepGroups(groups));
    kernel.onReady(() => this.load());
    document.addEventListener(NOTES_DRAWN, () => this.restore());
    setInterval(() => document.visibilityState === 'visible' && this.draw(), MINUTE);
  }

  build() {
    this.entry.append(icon('notes'), element('span', 'screen-title', 'Notes'), element('span', 'count'));
    this.entry.addEventListener('click', () => this.show(!this.shown));
    this.search = element('input', 'note-search-field');
    Object.assign(this.search, { type: 'search', placeholder: 'Search notes', autocomplete: 'off', spellcheck: false });
    this.search.setAttribute('aria-label', 'Search notes');
    this.search.addEventListener('input', () => this.draw());
    this.search.addEventListener('keydown', (event) => {
      if (event.code !== 'Escape' || !this.search.value) return;
      event.preventDefault();
      this.search.value = '';
      this.draw();
    });
    const field = element('label', 'note-search');
    field.append(icon('search'), this.search);
    const head = element('div', 'note-list-head');
    head.append(
      iconButton('back', 'Back to sessions', () => this.show(false)),
      element('h2', '', 'Notes'),
      iconButton('group', 'New group', () => this.newGroup([])),
    );
    this.error = element('p', 'error');
    this.error.setAttribute('role', 'alert');
    this.error.hidden = true;
    this.rows = element('div', 'note-rows');
    this.rows.setAttribute('role', 'list');
    this.section.append(head, field, this.error, this.rows);
    this.section.addEventListener('contextmenu', (event) => this.contextMenu(event));
    this.drag = new NoteDrag(this);
  }

  async load() {
    try {
      this.keepGroups((await this.kernel.call('kernel.noteGroups.list')).groups);
    } catch {
      // The connection dropped; the next one reads again.
    }
  }

  keepGroups(groups) {
    this.groups = groups;
    this.changed();
  }

  // The first time the notes are known, the list and the note open when the page was left
  // come back.
  restore() {
    if (this.restored !== null) {
      const id = this.restored;
      this.restored = null;
      this.show(true, false);
      if (id) this.page.open(id);
    }
    this.changed();
  }

  // Notes, groups or the versions seen changed.
  changed() {
    this.page.draw();
    this.draw();
  }

  get shown() {
    return this.aside.dataset.list === 'notes';
  }

  // Show the list in place of the sessions, or the sessions again, which closes the note.
  show(shown, focus = true) {
    if (shown) this.aside.dataset.list = 'notes';
    else delete this.aside.dataset.list;
    if (!shown) this.page.close();
    this.draw();
    if (shown && focus) this.search.focus();
  }

  open(id) {
    this.page.open(id);
    this.draw();
  }

  // A session was chosen: the sessions show again.
  leave() {
    if (this.shown) this.show(false);
  }

  keep() {
    if (this.shown) this.storage.setItem(SHOWN, this.page.id ?? '');
    else this.storage.removeItem(SHOWN);
  }

  nameOf(id) {
    return this.sessions.get(id)?.name ?? null;
  }

  draw() {
    const all = this.notes.notes;
    this.entry.querySelector('.count').textContent = all.size || '';
    if (this.shown) this.entry.setAttribute('aria-current', 'page');
    else this.entry.removeAttribute('aria-current');
    this.keep();
    if (!this.shown) {
      this.rows.replaceChildren();
      return;
    }
    if (this.drag.owes()) return;
    const words = searched(this.search.value);
    const units = shownUnits(arrange(all, this.groups), words, (id) => this.nameOf(id));
    if (this.draft !== null) units.unshift({ group: { id: '', name: 'New group', notes: [] }, notes: [], open: true });
    const empty = all.size === 0 ? 'No notes yet. An agent writes one for you when it has something to keep.' : 'No note matches.';
    this.keepFocus(() => {
      const drawn = units.map((unit) => (unit.note ? this.row(unit.note) : this.group(unit)));
      this.rows.replaceChildren(...(drawn.length ? drawn : [element('p', 'empty', empty)]));
    });
  }

  // Draw again with the focus kept on the same control of the same note or group.
  keepFocus(draw) {
    const focus = this.rows.contains(document.activeElement) ? document.activeElement : null;
    const owner = focus?.closest('[data-id], [data-group]');
    const name = this.editing?.input;
    const { selectionStart, selectionEnd } = name ?? {};
    draw();
    if (name && focus === name && name.isConnected) {
      name.focus();
      name.setSelectionRange(selectionStart, selectionEnd);
    } else if (owner && focus.dataset.focus) {
      const key = owner.dataset.id ? `[data-id="${CSS.escape(owner.dataset.id)}"]` : `[data-group="${CSS.escape(owner.dataset.group)}"]`;
      this.rows.querySelector(`${key} [data-focus="${focus.dataset.focus}"]`)?.focus({ preventScroll: true });
    }
  }

  row(note) {
    const row = element('div', 'note-row');
    row.dataset.id = note.id;
    row.setAttribute('role', 'listitem');
    row.draggable = this.naming?.note !== note.id;
    if (this.page.id === note.id) row.setAttribute('aria-current', 'true');
    const line = changedLine(note, (id) => this.nameOf(id));
    const main = element(this.naming?.note === note.id ? 'div' : 'button', 'note-row-main');
    const title = this.naming?.note === note.id ? this.nameInput(note) : element('span', 'note-row-title', note.title);
    const top = element('span', 'note-row-top');
    top.append(title);
    if (unseen(note, readSeen(this.storage))) {
      const mark = element('span', 'note-row-new');
      mark.title = 'Changed since you last had it open';
      top.append(mark, element('span', 'visually-hidden', 'changed'));
    }
    const facts = element('span', 'note-row-facts');
    const when = element('span', 'note-row-when', line.text);
    when.title = line.title;
    facts.append(when, this.marks(note));
    main.append(top, facts);
    if (main.tagName === 'BUTTON') {
      main.type = 'button';
      main.dataset.focus = 'open';
      main.title = note.title;
      main.addEventListener('click', () => this.open(note.id));
    }
    const more = iconButton('more', `More actions for ${note.title}`, (control) => this.rowMenu(note, control));
    more.dataset.focus = 'more';
    more.setAttribute('aria-haspopup', 'menu');
    row.append(main, more);
    this.drag.follow(row, { note: note.id });
    return row;
  }

  marks(note) {
    const marks = element('span', 'holders');
    if (note.holders.length === 0) marks.append(element('span', 'holders-none', 'no session'));
    marks.append(...note.holders.slice(0, MOST_MARKS).map((id) => holderMark(id, this.sessions)));
    const more = note.holders.slice(MOST_MARKS).map((id) => this.nameOf(id) ?? 'a removed session');
    if (more.length) {
      const count = element('span', 'holders-more', `+${more.length}`);
      count.title = more.join(', ');
      count.setAttribute('aria-label', `and ${more.length} more: ${more.join(', ')}`);
      marks.append(count);
    }
    return marks;
  }

  // The field a name is written in, the same one while the list is drawn again.
  field(key, made) {
    if (this.editing?.key !== key) this.editing = { key, input: made() };
    return this.editing.input;
  }

  nameInput(note) {
    return this.field(`note:${note.id}`, () => nameField({
      value: note.title,
      label: `New title for ${note.title}`,
      limit: 200,
      done: (title) => this.renameNote(note, title),
    }));
  }

  group({ group, notes, open }) {
    const part = element('div', 'note-group');
    part.dataset.group = group.id;
    const head = element('div', 'note-group-head');
    const naming = this.naming?.group === group.id || (this.draft !== null && group.id === '');
    head.draggable = !naming && group.id !== '';
    const fold = iconButton('fold', `${open ? 'Fold' : 'Unfold'} ${group.name}`, () => this.change(group, { open: !open }));
    fold.dataset.focus = 'fold';
    fold.setAttribute('aria-expanded', String(open));
    const name = naming ? this.groupName(group) : element('span', 'note-group-name', group.name);
    if (!naming) {
      name.title = `${group.name}\nDouble-click to rename`;
      name.addEventListener('dblclick', () => this.rename({ group: group.id }));
    }
    head.append(fold, name, element('span', 'count', String(group.notes.length || '')));
    if (group.id !== '' && !naming) {
      const actions = element('span', 'row-actions');
      actions.append(
        iconButton('rename', `Rename ${group.name}`, () => this.rename({ group: group.id })),
        iconButton('close', `Ungroup ${group.name}; its notes stay`, () => this.dissolve(group)),
      );
      head.append(actions);
    }
    head.addEventListener('keydown', (event) => this.groupKey(event, group));
    this.drag.follow(head, { group: group.id });
    part.append(head);
    if (open) {
      const body = element('div', 'note-group-body');
      body.append(...(notes.length ? notes.map((note) => this.row(note)) : [element('p', 'empty', 'No notes. Drag one here.')]));
      part.append(body);
    }
    return part;
  }

  groupName(group) {
    const draft = group.id === '';
    return this.field(draft ? 'draft' : `group:${group.id}`, () => nameField({
      value: group.name,
      label: draft ? 'Name of the new group' : `New name for ${group.name}`,
      limit: 80,
      done: (name) => (draft ? this.makeGroup(name) : this.renameGroup(group, name)),
    }));
  }

  groupKey(event, group) {
    if (!event.altKey || (event.code !== 'ArrowUp' && event.code !== 'ArrowDown') || event.target.matches('input')) return;
    event.preventDefault();
    this.step(group, event.code === 'ArrowUp' ? -1 : 1);
  }

  rename(naming) {
    this.naming = naming;
    this.editing = null;
    this.draw();
    const input = this.rows.querySelector('input.rename');
    input?.focus();
    input?.select();
  }

  // A new group, its name asked at once at the top of the list, with the notes given; it is
  // made only once its name is kept, so that Escape leaves nothing.
  newGroup(notes) {
    if (!this.shown) this.show(true);
    this.search.value = '';
    this.draft = { notes };
    this.rename(null);
  }

  async makeGroup(name) {
    const { draft } = this;
    this.draft = null;
    this.editing = null;
    if (name === null) return this.draw();
    const params = { name: name || 'New group', notes: draft.notes, before: this.groups[0]?.id ?? null };
    return this.act('kernel.noteGroups.create', params);
  }

  async renameGroup(group, name) {
    this.naming = null;
    this.editing = null;
    if (!name || name === group.name) return this.draw();
    return this.act('kernel.noteGroups.change', { id: group.id, name });
  }

  async renameNote(note, title) {
    this.naming = null;
    this.editing = null;
    if (!title || title === note.title) return this.draw();
    return this.act('kernel.notes.rename', { id: note.id, title });
  }

  change(group, change) {
    return this.act('kernel.noteGroups.change', { id: group.id, ...change });
  }

  dissolve(group) {
    return this.act('kernel.noteGroups.dissolve', { id: group.id });
  }

  step(group, by) {
    const moved = stepped(group.id, this.groups.map((each) => each.id), by);
    return moved && this.act('kernel.noteGroups.move', { id: group.id, ...moved });
  }

  place(id, group) {
    return this.act('kernel.noteGroups.place', { note: id, group });
  }

  async act(method, params) {
    this.draw();
    this.showError('');
    try {
      await this.kernel.call(method, params);
    } catch (error) {
      this.showError(errorText(error));
    }
  }

  showError(text) {
    this.error.textContent = text;
    this.error.hidden = !text;
  }

  rowMenu(note, anchor, at = null) {
    const live = liveHolders(note, this.sessions);
    const inGroup = groupOf(this.groups, note.id);
    const beside = live.map((session) => ({
      label: `Open beside ${session.name}`,
      mark: holderMark(session.id, this.sessions),
      action: () => this.openBeside(session.id, note.id),
    }));
    const groups = () => [
      ...this.groups.map((group) => ({ label: group.name, current: group === inGroup, action: () => group === inGroup || this.place(note.id, group.id) })),
      ...(this.groups.length ? [{ line: true }] : []),
      { label: 'New group…', action: () => this.newGroup([note.id]) },
      ...(inGroup ? [{ label: 'No group', action: () => this.place(note.id, null) }] : []),
    ];
    this.menu.show({
      anchor,
      at,
      label: `Actions for ${note.title}`,
      items: [
        ...beside,
        ...(beside.length ? [{ line: true }] : []),
        { label: 'Attach to a session', items: () => this.page.attachItems(note) },
        { label: 'Move to a group', items: groups },
        { label: 'Rename', action: () => this.rename({ note: note.id }) },
        { line: true },
        { label: 'Delete…', danger: true, action: () => this.notes.askToDelete(note.id, null) },
      ],
    });
  }

  openBeside(session, id) {
    this.page.openBeside(session, id);
  }

  groupMenu(group, anchor, at) {
    const order = this.groups.map((each) => each.id);
    this.menu.show({
      anchor,
      at,
      label: `Actions for ${group.name}`,
      items: [
        { label: 'Rename', action: () => this.rename({ group: group.id }) },
        ...(stepped(group.id, order, -1) ? [{ label: 'Move up', action: () => this.step(group, -1) }] : []),
        ...(stepped(group.id, order, 1) ? [{ label: 'Move down', action: () => this.step(group, 1) }] : []),
        { label: 'New group', action: () => this.newGroup([]) },
        { line: true },
        { label: 'Ungroup; its notes stay', action: () => this.dissolve(group) },
      ],
    });
  }

  // A right click, or the menu key: a note's actions on its row, a group's on its head,
  // and a new group elsewhere in the list.
  contextMenu(event) {
    if (event.target.closest('input')) return;
    event.preventDefault();
    const at = event.clientX || event.clientY ? { x: event.clientX, y: event.clientY } : null;
    const row = event.target.closest('.note-row');
    const head = event.target.closest('.note-group-head');
    const group = head && this.groups.find((each) => each.id === head.parentElement.dataset.group);
    if (row) this.rowMenu(this.notes.notes.get(row.dataset.id), row.querySelector('[data-focus="more"]'), at);
    else if (group) this.groupMenu(group, head.querySelector('[data-focus="fold"]'), at);
    else this.menu.show({ anchor: this.rows, at, label: 'Notes', items: [{ label: 'New group', action: () => this.newGroup([]) }] });
  }
}

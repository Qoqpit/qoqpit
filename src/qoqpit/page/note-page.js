// A note shown by itself in the main area, opened from the list of every note
// (note-list.js) without choosing a session: the marks of the sessions that hold it, when it
// changed and who wrote it, opening it beside a session that holds it, attaching it to
// another, editing (note-editor.js), renaming and deleting it, and the note in a frame that
// runs no script, with what changed since the person last had it open marked. It is shown as
// the main area's tab, in the room of the plugins' screens, and goes when another tab or a
// session takes its place.

import { noteDocument } from './note-document.js';
import { nameField } from './menu.js';
import { NoteEditor } from './note-editor.js';
import { NoteHistory } from './note-history.js';
import { keepSeen, markBase, readSeen, unseen } from './note-model.js';
import { pdfButton } from './note-pdf.js';
import { noteTheme } from './note-theme.js';
import { PictureViewer } from './picture-viewer.js';
import { markOf, markWords, sessionMark } from './session-mark.js';
import { aboutLine, NOTES_DRAWN } from './notes.js';
import { errorText } from './sidebar.js';

const FRAME_SANDBOX = 'allow-same-origin allow-popups allow-popups-to-escape-sandbox';

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, action, className = 'small ghost') {
  const control = element('button', className, text);
  control.type = 'button';
  control.addEventListener('click', () => action(control));
  return control;
}

// The mark of a session that holds a note, named in its tooltip and for a screen reader.
// `sessions` has get(id) and names(), as the sidebar knows them.
export function holderMark(id, sessions) {
  const session = sessions.get(id);
  const name = session === null ? 'A removed session' : session.name;
  const ended = session?.state === 'ended';
  const mark = markOf(session ?? { harness: '' }, sessions.names());
  const node = sessionMark(mark);
  node.title = [ended ? `${name} (ended)` : name, ...(session ? markWords(mark) : [])].join('\n');
  const holder = element('span', 'holder');
  holder.classList.toggle('ended', ended || session === null);
  holder.setAttribute('role', 'img');
  holder.setAttribute('aria-label', ended ? `${name}, ended` : name);
  holder.append(node);
  return holder;
}

// The sessions that hold the note and still run an agent, which it can open beside.
export function liveHolders(note, sessions) {
  return note.holders.map((id) => sessions.get(id)).filter((session) => session !== null && session.state !== 'ended');
}

export class NotePage {
  // `notes` is the NotesView, with every note; `menu` the list's Menu; `openBeside(session,
  // id)` opens the note beside a session's chat; `closeScreens()` leaves a plugin's screen.
  constructor({ kernel, main, root, storage, notes, sessions, menu, openBeside, closeScreens, closed }) {
    Object.assign(this, { kernel, main, storage, notes, sessions, menu, openBeside, closeScreens, closed });
    this.room = root.querySelector('#screen');
    this.id = null;
    this.tab = null;
    this.shown = null;
    this.ticket = 0;
    this.renaming = false;
    this.build();
    this.editor = new NoteEditor({
      kernel,
      room: this.node,
      frame: this.frame,
      nameOf: (id) => sessions.get(id)?.name ?? null,
      ended: (how) => how !== 'left' && this.actions.querySelector('[data-action="Edit"]')?.focus(),
    });
    document.addEventListener('qoqpit:appearance', () => this.shown && this.render());
    document.addEventListener('visibilitychange', () => this.seenNow());
  }

  build() {
    this.node = element('section', 'note-page');
    this.node.setAttribute('aria-label', 'Note');
    this.node.hidden = true;
    const head = element('header', 'note-page-head');
    this.holders = element('div', 'note-holders');
    this.about = element('p', 'note-page-about');
    this.actions = element('div', 'note-page-actions');
    this.error = element('p', 'error');
    this.error.setAttribute('role', 'alert');
    this.error.hidden = true;
    head.append(this.holders, this.about, this.actions, this.error);
    this.frame = element('iframe', 'note-page-frame');
    this.frame.setAttribute('sandbox', FRAME_SANDBOX);
    this.frame.referrerPolicy = 'no-referrer';
    new PictureViewer().watch(this.frame);
    this.failure = element('p', 'placeholder');
    this.failure.setAttribute('role', 'alert');
    this.failure.hidden = true;
    this.node.append(head, this.frame, this.failure);
    const nameOf = (id) => this.sessions.get(id)?.name ?? null;
    this.history = new NoteHistory({ kernel: this.kernel, container: this.node, frame: this.frame, nameOf, current: () => this.shown, back: () => this.shown && this.render() });
    this.about.after(this.history.node);
  }

  // Show the note `id` by itself in the main area.
  open(id) {
    if (this.notes.notes.get(id) === undefined) return;
    if (this.id !== id) {
      this.editor.leave();
      this.clear();
    }
    this.closeScreens();
    this.id = id;
    this.renaming = false;
    this.draw();
  }

  // Show the session again in the main area.
  close() {
    if (this.id === null) return;
    const { tab } = this;
    this.leave();
    if (this.main.tab === tab) this.main.showTab(null);
  }

  leave() {
    this.editor.leave();
    this.id = null;
    this.tab = null;
    this.node.remove();
    this.menu.close(false);
    this.clear();
    this.closed();
  }

  clear() {
    this.history.leave(false);
    this.ticket += 1;
    this.shown = null;
    this.frame.srcdoc = '';
  }

  // Draw the open note again after a change: its title, holders and line, and its content
  // when it is a newer version; a deleted note closes the page.
  draw() {
    if (this.id === null) return;
    const note = this.notes.notes.get(this.id);
    if (note === undefined) {
      this.close();
      return;
    }
    if (this.tab?.title !== note.title || this.main.tab !== this.tab) this.showTab(note);
    this.drawHead(note);
    if (this.shown?.version >= note.version) this.seenNow();
    else if (this.reading?.version !== note.version) this.read(note);
  }

  showTab(note) {
    this.tab = { title: note.title, closed: () => this.tab === this.main.tab || this.leave() };
    if (!this.node.isConnected) this.room.append(this.node);
    for (const child of this.room.children) child.hidden = child !== this.node;
    this.main.showTab(this.tab);
  }

  drawHead(note) {
    const chips = note.holders.map((id) => {
      const mark = holderMark(id, this.sessions);
      const name = mark.getAttribute('aria-label');
      for (const attribute of ['role', 'aria-label']) mark.removeAttribute(attribute);
      mark.append(element('span', 'holder-name', name));
      return mark;
    });
    const none = element('span', 'note-holders-none', 'No session holds this note');
    this.holders.replaceChildren(...(chips.length ? [element('span', '', 'Held by'), ...chips] : [none]));
    this.about.textContent = aboutLine(note, (id) => this.sessions.get(id)?.name ?? null);
    if (this.renaming) return;
    const focused = this.actions.contains(document.activeElement) ? document.activeElement.dataset.action : null;
    const live = liveHolders(note, this.sessions);
    const controls = [
      live.length === 1 ? button(`Open beside ${live[0].name}`, () => this.openBeside(live[0].id, note.id), 'small') : null,
      live.length > 1 ? this.besideButton(note, live) : null,
      button('Attach to a session', (control) => this.attachMenu(control, note)),
      button('Edit', () => this.shown?.id === note.id && this.editor.start(this.shown)),
      this.history.button,
      pdfButton({ kernel: this.kernel, note: () => this.shown, say: (text) => this.showError(text) }),
      button('Rename', () => this.startRename(note)),
      button('Delete', () => this.notes.askToDelete(note.id, null)),
    ].filter((control) => control !== null);
    for (const control of controls) control.dataset.action = control.textContent;
    controls.find((control) => control.textContent === 'Attach to a session').setAttribute('aria-haspopup', 'menu');
    this.actions.replaceChildren(...controls);
    if (focused) controls.find((control) => control.dataset.action === focused)?.focus();
  }

  besideButton(note, live) {
    const control = button('Open beside a session', () => this.menu.show({
      anchor: control,
      label: 'Open beside a session',
      items: live.map((session) => ({ label: session.name, mark: holderMark(session.id, this.sessions), action: () => this.openBeside(session.id, note.id) })),
    }), 'small');
    control.setAttribute('aria-haspopup', 'menu');
    return control;
  }

  // The sessions the note can be attached to: those that run an agent and do not hold it.
  attachItems(note) {
    const sessions = this.sessions.all().filter((session) => session.state !== 'ended' && !note.holders.includes(session.id));
    if (sessions.length === 0) return [{ text: 'Every session holds this note' }];
    return sessions.map((session) => ({
      label: session.name,
      mark: holderMark(session.id, this.sessions),
      action: () => this.attach(note.id, session.id),
    }));
  }

  attachMenu(anchor, note) {
    this.menu.show({ anchor, label: 'Attach to a session', items: this.attachItems(note) });
  }

  async attach(id, session) {
    this.showError('');
    try {
      await this.kernel.call('kernel.notes.attach', { id, session });
    } catch (error) {
      this.showError(errorText(error));
    }
  }

  startRename(note) {
    this.renaming = true;
    const field = nameField({
      value: note.title,
      label: 'Note title',
      limit: 200,
      done: (title) => this.rename(note.id, title),
    });
    this.actions.replaceChildren(field);
    field.focus();
    field.select();
  }

  async rename(id, title) {
    this.renaming = false;
    this.showError('');
    try {
      if (title !== null && title !== this.notes.notes.get(id)?.title) {
        if (!title) throw new Error('Enter a note title.');
        await this.kernel.call('kernel.notes.rename', { id, title });
      }
    } catch (error) {
      this.showError(Array.isArray(error.data) ? error.data.map(({ msg }) => msg).join(' ') : errorText(error));
    }
    if (this.id === id) this.draw();
    this.actions.querySelector('[data-action="Rename"]')?.focus();
  }

  showError(text) {
    this.error.textContent = text;
    this.error.hidden = !text;
  }

  // Read the note, and the version last had open to mark what changed since.
  async read(note) {
    const ticket = ++this.ticket;
    this.reading = { version: note.version };
    const base = markBase(note, readSeen(this.storage));
    const read = (version) => this.kernel.call('kernel.notes.get', version === null ? { id: note.id } : { id: note.id, version });
    let current;
    let before = null;
    try {
      [current, before] = await Promise.all([read(null), base === null ? null : read(base).catch(() => null)]);
    } catch (error) {
      if (ticket === this.ticket) this.fail(`The note could not be read: ${errorText(error)}`);
      return;
    } finally {
      if (ticket === this.ticket) this.reading = null;
    }
    if (ticket !== this.ticket || this.id !== note.id) return;
    this.shown = { ...current, previous: before?.content ?? null };
    this.render();
    this.seenNow();
  }

  render() {
    if (this.history.earlier) return this.history.render();
    const { name, tokens } = noteTheme();
    this.frame.srcdoc = noteDocument(this.shown.content, { previous: this.shown.previous, theme: name, tokens }).html;
    this.frame.title = this.shown.title;
    this.frame.hidden = false;
    this.failure.hidden = true;
  }

  fail(text) {
    this.failure.textContent = text;
    this.failure.hidden = false;
    this.frame.hidden = true;
  }

  // The person has the note open: its version counts as seen.
  seenNow() {
    if (this.shown === null || !this.node.isConnected || this.node.hidden || document.visibilityState !== 'visible') return;
    if (!unseen(this.shown, readSeen(this.storage))) return;
    keepSeen(this.storage, this.shown.id, this.shown.version);
    document.dispatchEvent(new Event(NOTES_DRAWN));
  }
}

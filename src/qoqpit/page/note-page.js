// A note shown by itself in the main area, opened from the list of every note
// (note-list.js) without choosing a session, under the same bar of one line as beside the
// chat (note-toolbar.js): its title, the marks of the sessions that hold it and the plus that
// attaches it to another, then opening it beside a session that holds it, Read aloud
// (note-reading.js), Edit (note-editor.js), History, PDF and More (Rename, Delete), History
// and PDF in More on a telephone, where opening it beside a session is an icon; the title,
// cut short, whole in its tooltip and on a tap; under it who changed it last and when, and
// the note in a frame that runs no script, with what changed since the person last had it
// open marked and the banner that says who changed it.
// Text selected in it has the chat's bar of actions (note-selection.js), without Comment, as
// no session is shown. It is shown as the main area's tab, in the room of the plugins'
// screens, and goes when another tab or a session takes its place.

import { noteDocument } from './note-document.js';
import { icon } from './icons.js';
import { nameField } from './menu.js';
import { NoteEditor } from './note-editor.js';
import { NoteHistory } from './note-history.js';
import { NoteSelection } from './note-selection.js';
import { keepSeen, markBase, readSeen, unseen } from './note-model.js';
import { pdfButton } from './note-pdf.js';
import { NoteReading } from './note-reading.js';
import { noteTheme } from './note-theme.js';
import {
  ChangeBanner,
  attachItems,
  drawAbout,
  drawHolders,
  element,
  holderMark,
  liveHolders,
  phoneTools,
  toolButton,
  wideOnly,
} from './note-toolbar.js';
import { PictureViewer } from './picture-viewer.js';
import { NOTES_DRAWN } from './notes.js';
import { errorText } from './sidebar.js';

const FRAME_SANDBOX = 'allow-same-origin allow-popups allow-popups-to-escape-sandbox';

// Open beside: its words on a computer; on a telephone its icon, the words left to a screen
// reader, so that the title keeps its room.
function button(text, action) {
  const control = element('button', 'tb note-beside');
  control.type = 'button';
  control.append(icon('split'), element('span', 'note-beside-text', text));
  control.addEventListener('click', () => action(control));
  return control;
}

export class NotePage {
  // `notes` is the NotesView, with every note and the page's speech; `menu` the list's Menu;
  // `openBeside(session, id)` opens the note beside a session's chat; `closeScreens()` leaves
  // a plugin's screen.
  constructor({ kernel, main, root, storage, notes, sessions, menu, openBeside, closeScreens, closed }) {
    Object.assign(this, { kernel, main, storage, notes, sessions, menu, openBeside, closeScreens, closed });
    this.room = root.querySelector('#screen');
    this.id = null;
    this.tab = null;
    this.shown = null;
    this.ticket = 0;
    this.field = null;
    this.build();
    this.editor = new NoteEditor({
      kernel,
      room: this.node,
      frame: this.frame,
      nameOf: (id) => sessions.get(id)?.name ?? null,
      ended: (how) => this.editEnded(how),
    });
    document.addEventListener('qoqpit:appearance', () => this.shown && this.render());
    document.addEventListener('visibilitychange', () => this.seenNow());
  }

  build() {
    this.node = element('section', 'note-page');
    this.node.setAttribute('aria-label', 'Note');
    this.node.hidden = true;
    const head = element('header', 'note-head note-page-head');
    const line = element('div', 'note-toolbar');
    line.setAttribute('role', 'group');
    line.setAttribute('aria-label', 'Note');
    this.heading = element('h2', 'note-heading');
    this.title = element('span', 'note-title');
    this.heading.append(this.title);
    this.title.addEventListener('click', () => this.showWholeTitle());
    this.holders = element('div', 'note-holders');
    const attach = toolButton('plus', 'Attach to a session', (control) => this.attachMenu(control, this.notes.notes.get(this.id)));
    attach.setAttribute('aria-haspopup', 'menu');
    this.beside = element('div', 'note-beside-slot');
    this.edit = toolButton('pen', 'Edit', () => this.startEdit());
    this.pdf = pdfButton({ kernel: this.kernel, note: () => this.shown, say: (text) => this.showError(text), bar: true });
    const more = toolButton('more', 'More for this note', (control) => this.moreMenu(control));
    more.setAttribute('aria-haspopup', 'menu');
    this.actions = element('div', 'note-tools note-page-actions');
    this.actions.append(this.beside, this.edit, this.pdf, more);
    line.append(this.heading, this.holders, attach, this.actions);
    this.about = element('p', 'note-about');
    this.error = element('p', 'error');
    this.error.setAttribute('role', 'alert');
    this.error.hidden = true;
    head.append(line, this.about, this.error);
    const shown = () => (this.shown?.id === this.id ? this.shown : null);
    this.readAloud = new NoteReading({ voice: this.notes.voice, note: shown, line: this.error, frame: () => this.frame });
    this.edit.before(this.readAloud.button);
    this.error.before(this.readAloud.strip);
    this.banner = new ChangeBanner(() => this.hideMarks());
    this.frame = element('iframe', 'note-page-frame');
    this.frame.setAttribute('sandbox', FRAME_SANDBOX);
    this.frame.referrerPolicy = 'no-referrer';
    new PictureViewer().watch(this.frame);
    this.failure = element('p', 'placeholder');
    this.failure.setAttribute('role', 'alert');
    this.failure.hidden = true;
    this.node.append(head, this.banner.node, this.frame, this.failure);
    this.selection = new NoteSelection({
      frame: this.frame,
      note: () => (this.node.isConnected && !this.node.hidden ? this.shown : null),
      editing: () => this.editor?.open ?? false,
    });
    this.history = new NoteHistory({ kernel: this.kernel, container: this.node, frame: this.frame, sessions: this.sessions, current: () => this.shown, back: () => this.shown && this.render() });
    this.edit.after(this.history.button);
    this.about.after(this.history.node);
    wideOnly(this.history.button, this.pdf);
  }

  // Edit the note shown; Edit, History and PDF wait meanwhile.
  startEdit() {
    if (this.shown?.id !== this.id) return;
    this.selection.hide();
    this.editor.start(this.shown);
    this.wait(true);
    this.banner.show(null);
  }

  editEnded(how) {
    this.wait(false);
    if (this.shown !== null) this.drawBanner();
    if (how !== 'left') this.edit.focus();
  }

  wait(on) {
    for (const control of [this.edit, this.history.button, this.pdf]) control.disabled = on;
  }

  moreMenu(anchor) {
    const id = this.id;
    this.menu.show({
      anchor,
      end: true,
      label: 'More for this note',
      items: [
        ...phoneTools({ history: this.history, pdf: this.pdf, anchor }),
        { label: 'Rename', icon: 'rename', action: () => this.startRename(this.notes.notes.get(id)) },
        { line: true },
        { label: 'Delete…', icon: 'remove', danger: true, action: () => this.notes.askToDelete(id, null) },
      ],
    });
  }

  // Show the note `id` by itself in the main area.
  open(id) {
    if (this.notes.notes.get(id) === undefined) return;
    if (this.id !== id) {
      this.editor.leave();
      this.clear();
      this.heading.classList.remove('note-heading-whole');
    }
    this.closeScreens();
    this.id = id;
    this.endRename();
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
    this.selection.hide();
    this.editor.leave();
    this.endRename();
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
    this.title.textContent = note.title;
    this.title.title = note.title;
    drawHolders(this.holders, note, this.sessions, (id) => holderMark(id, this.sessions));
    drawAbout(this.about, note, this.sessions);
    this.readAloud.show(note.id);
    const focused = this.beside.contains(document.activeElement) ? document.activeElement.dataset.action : null;
    const live = liveHolders(note, this.sessions);
    const control = live.length === 1 ? button(`Open beside ${live[0].name}`, () => this.openBeside(live[0].id, note.id)) : live.length > 1 ? this.besideButton(note, live) : null;
    if (control) control.dataset.action = 'beside';
    this.beside.replaceChildren(...(control ? [control] : []));
    if (focused) control?.focus();
  }

  // A tap on a title cut short shows it whole over more lines, and a second tap cuts it again.
  showWholeTitle() {
    const whole = this.heading.classList.contains('note-heading-whole');
    if (whole || this.title.scrollWidth > this.title.clientWidth) this.heading.classList.toggle('note-heading-whole', !whole);
  }

  besideButton(note, live) {
    const control = button('Open beside a session', () => this.menu.show({
      anchor: control,
      label: 'Open beside a session',
      items: live.map((session) => ({ label: session.name, mark: holderMark(session.id, this.sessions), action: () => this.openBeside(session.id, note.id) })),
    }));
    control.setAttribute('aria-haspopup', 'menu');
    return control;
  }

  // The sessions the note can be attached to: those that run an agent and do not hold it.
  attachItems(note) {
    return attachItems(note, this.sessions, (session) => this.attach(note.id, session));
  }

  attachMenu(anchor, note) {
    if (note === undefined) return;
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

  // The title becomes a field in place: Enter or leaving it keeps the title, Escape the old one.
  startRename(note) {
    if (note === undefined) return;
    this.endRename();
    this.field = nameField({
      value: note.title,
      label: 'Note title',
      limit: 200,
      done: (title) => this.rename(note.id, title),
    });
    this.heading.hidden = true;
    this.heading.after(this.field);
    this.field.focus();
    this.field.select();
  }

  endRename() {
    this.field?.remove();
    this.field = null;
    this.heading.hidden = false;
  }

  async rename(id, title) {
    const focused = this.field?.contains(document.activeElement);
    this.endRename();
    if (focused) this.actions.querySelector('[aria-label="More for this note"]').focus();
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
    const whileRead = this.shown?.id === note.id;
    this.shown = { ...current, previous: before?.content ?? null, whileRead };
    this.render();
    this.seenNow();
  }

  render() {
    if (this.history.earlier) return this.history.render();
    const { name, tokens } = noteTheme();
    const { html, marked } = noteDocument(this.shown.content, { previous: this.shown.previous, theme: name, tokens });
    this.shown.marked = marked > 0;
    this.frame.srcdoc = html;
    this.frame.title = this.shown.title;
    this.frame.hidden = false;
    this.failure.hidden = true;
    this.drawBanner();
  }

  // The banner while the note shown has its changes marked, not while it is edited.
  drawBanner() {
    const marked = this.shown?.marked && !this.editor?.open && !this.history.earlier;
    this.banner.show(marked ? this.shown : null, (id) => this.sessions.get(id)?.name ?? null, this.shown?.whileRead);
  }

  hideMarks() {
    if (this.shown === null) return;
    this.shown.previous = null;
    this.render();
    this.edit.focus();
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

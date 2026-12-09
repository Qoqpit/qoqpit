// The bar of the note beside the chat (notes.js), one line in the cockpit's order: the note's
// title, which picks another of the session's notes or starts or attaches one; the marks of
// the sessions that hold it and the plus that attaches it to another; then Read aloud
// (note-reading.js), Edit, History, PDF, More (Rename, Detach, Delete) and Close as icon
// buttons (note-toolbar.js); on a telephone History and PDF are in More. Under it,
// who changed the note last and when, and a line that says why an action failed. Renaming
// turns the title into a field in place.

import { icon } from './icons.js';
import { Menu, nameField } from './menu.js';
import { heldBy } from './note-model.js';
import { pdfButton } from './note-pdf.js';
import { NoteReading } from './note-reading.js';
import { agoWords, attachItems, drawAbout, drawHolders, element, holderMark, phoneTools, toolButton, wideOnly } from './note-toolbar.js';
import { errorText } from './sidebar.js';

function problemOf(error) {
  return Array.isArray(error.data) ? error.data.map(({ msg }) => msg).join(' ') : errorText(error);
}

export class NoteBar {
  // `view` is the NotesView: its kernel, sessions, notes, the session and the note shown, and
  // the page's speech.
  constructor(view) {
    this.view = view;
    this.menu = new Menu(document.body);
    this.renaming = null;
    this.field = null;
    this.detaching = false;
    this.node = element('header', 'note-head');
    const line = element('div', 'note-toolbar');
    line.setAttribute('role', 'group');
    line.setAttribute('aria-label', 'Note');
    this.heading = element('h2', 'note-heading');
    this.title = element('button', 'note-title');
    this.title.type = 'button';
    this.title.setAttribute('aria-haspopup', 'menu');
    this.titleText = element('span', 'note-title-text');
    this.title.append(this.titleText, icon('fold'));
    this.title.addEventListener('click', () => this.notesMenu());
    this.heading.append(this.title);
    this.holders = element('div', 'note-holders');
    this.attachTo = toolButton('plus', 'Attach to a session', (control) => this.attachMenu(control));
    this.attachTo.setAttribute('aria-haspopup', 'menu');
    this.edit = toolButton('pen', 'Edit', () => view.startEdit());
    this.pdf = pdfButton({ kernel: view.kernel, note: () => view.shown, say: (text) => this.showError(text), bar: true });
    this.more = toolButton('more', 'More for this note', (control) => this.moreMenu(control));
    this.more.setAttribute('aria-haspopup', 'menu');
    const close = toolButton('close', 'Close the note', () => view.main.choose('chat'));
    this.tools = element('div', 'note-tools');
    this.tools.append(this.edit, this.pdf, this.more, close);
    line.append(this.heading, this.holders, this.attachTo, this.tools);
    this.about = element('p', 'note-about');
    this.error = element('p', 'error');
    this.error.setAttribute('role', 'alert');
    this.error.hidden = true;
    this.node.append(line, this.about, this.error);
    const shown = () => (view.shown?.id === view.current()?.id ? view.shown : null);
    this.readAloud = new NoteReading({ voice: view.voice, note: shown, line: this.error, frame: () => view.frame });
    this.edit.before(this.readAloud.button);
    this.error.before(this.readAloud.strip);
  }

  // Put History's button after Edit and its strip under the line of who changed it.
  hold(history) {
    this.history = history;
    this.edit.after(history.button);
    this.about.after(history.node);
    wideOnly(history.button, this.pdf);
  }

  draw(note) {
    const { sessions } = this.view;
    this.titleText.textContent = note.title;
    this.title.title = `${note.title}: the notes of this session`;
    drawHolders(this.holders, note, sessions, (id) => holderMark(id, sessions));
    drawAbout(this.about, note, sessions);
    this.readAloud.show(note.id);
  }

  showError(text = '') {
    this.error.textContent = text;
    this.error.hidden = !text;
  }

  // Edit, History and PDF wait while the note is edited.
  wait(on) {
    for (const control of [this.edit, this.history.button, this.pdf]) control.disabled = on;
  }

  // The title's menu: the session's notes, the one shown checked, then New note and Attach a
  // note, as the cockpit's.
  notesMenu() {
    const { view } = this;
    const open = view.current();
    const notes = heldBy(view.notes, view.session).map((note) => ({
      label: note.title,
      icon: 'notes',
      description: agoWords(note.updated),
      current: note === open,
      action: () => note === open || view.open(note.id),
    }));
    this.menu.show({
      anchor: this.title,
      label: 'Notes of this session',
      items: [
        { heading: 'Notes of this session' },
        ...notes,
        { line: true },
        { label: 'New note…', icon: 'plus', action: () => view.newNote() },
        { label: 'Attach a note…', icon: 'attach-note', action: () => view.openPicker() },
      ],
    });
  }

  attachMenu(anchor) {
    const note = this.view.current();
    if (note === null) return;
    const attach = async (session) => {
      try {
        await this.view.kernel.call('kernel.notes.attach', { id: note.id, session });
      } catch (error) {
        this.showError(errorText(error));
      }
    };
    this.menu.show({ anchor, label: 'Attach to a session', items: attachItems(note, this.view.sessions, attach) });
  }

  moreMenu(anchor) {
    this.menu.show({
      anchor,
      end: true,
      label: 'More for this note',
      items: [
        ...phoneTools({ history: this.history, pdf: this.pdf, anchor }),
        { label: 'Rename', icon: 'rename', action: () => this.startRename() },
        { label: 'Detach from this session', icon: 'detach-note', action: () => this.detach() },
        { line: true },
        { label: 'Delete…', icon: 'remove', danger: true, action: () => this.view.askToDelete() },
      ],
    });
  }

  // The title becomes a field: Enter or leaving it keeps the title, Escape the old one.
  startRename() {
    const note = this.view.current();
    if (note === null) return;
    this.endRename();
    this.showError();
    this.renaming = { id: note.id };
    this.field = nameField({ value: note.title, label: 'Note title', limit: 200, done: (title) => this.rename(title) });
    this.heading.hidden = true;
    this.heading.after(this.field);
    this.field.focus();
    this.field.select();
  }

  endRename(focus = false) {
    this.renaming = null;
    this.field?.remove();
    this.field = null;
    this.heading.hidden = false;
    if (focus) this.more.focus();
  }

  async rename(title) {
    const edit = this.renaming;
    if (edit === null) return;
    const focused = this.field?.contains(document.activeElement) || document.activeElement === document.body;
    this.endRename(focused);
    if (title === null || title === this.view.notes.get(edit.id)?.title) return;
    try {
      if (!title) throw new Error('Enter a note title.');
      await this.view.kernel.call('kernel.notes.rename', { id: edit.id, title });
    } catch (error) {
      if (this.view.current()?.id === edit.id) this.showError(problemOf(error));
    }
  }

  async detach() {
    const { view } = this;
    if (this.detaching || view.current() === null) return;
    const { id } = view.current();
    const session = view.session.id;
    this.showError();
    this.detaching = true;
    try {
      await view.kernel.call('kernel.notes.detach', { id, session });
    } catch (error) {
      if (view.session?.id === session && view.current()?.id === id) this.showError(errorText(error));
    } finally {
      this.detaching = false;
    }
  }
}

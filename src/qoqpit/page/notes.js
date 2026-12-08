// The notes of the chosen session: buttons in the head before its views, and the view "note",
// which shows the open one beside the chat in a frame that runs no script and loads nothing
// from another site, with what changed since the person last had it open marked. An open
// note is drawn again by itself when it is written, and Edit opens the person's editor in
// its place (note-editor.js). The logic is in note-model.js and note-document.js.

import { noteDocument } from './note-document.js';
import { NoteEditor } from './note-editor.js';
import { NoteHistory } from './note-history.js';
import { writerName } from './note-list-model.js';
import {
  attachChoices,
  deleteDetail,
  forgetSeen,
  heldBy,
  keepOpen,
  keepSeen,
  markBase,
  openNote,
  opensItself,
  readOpen,
  readSeen,
  unseen,
} from './note-model.js';
import { pdfButton } from './note-pdf.js';
import { icon } from './icons.js';
import { noteTheme } from './note-theme.js';
import { PictureViewer } from './picture-viewer.js';
import { errorText } from './sidebar.js';

export const NOTE_VIEW = 'note';
// Told on the document whenever the notes or the versions seen change.
export const NOTES_DRAWN = 'qoqpit:notes';
const FRAME_SANDBOX = 'allow-same-origin allow-popups allow-popups-to-escape-sandbox';

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, action) {
  const control = element('button', 'small ghost', text);
  control.type = 'button';
  control.addEventListener('click', action);
  return control;
}

function showError(line, text = '') {
  line.textContent = text;
  line.hidden = !text;
}

// The line under a note's title: its version, who wrote it and when.
export function aboutLine(note, nameOf) {
  const writer = writerName(note, nameOf);
  const when = note.written ? ` · ${new Date(note.written).toLocaleString()}` : '';
  return `Version ${note.version} · written by ${writer}${when}`;
}

export class NotesView {
  // `nameOf` gives a session's name by its id.
  constructor({ kernel, main, root, storage, nameOf = () => null }) {
    this.kernel = kernel;
    this.main = main;
    this.storage = storage;
    this.nameOf = nameOf;
    this.bar = root.querySelector('#notes');
    this.tabs = root.querySelector('#note-tabs');
    this.attachButton = root.querySelector('#attach-note');
    this.attachButton.append(icon('paperclip'));
    this.picker = root.querySelector('#attach-note-dialog');
    this.confirmation = root.querySelector('#delete-note-dialog');
    this.room = root.querySelector('#note');
    this.notes = new Map();
    this.session = null;
    this.shown = null;
    this.ticket = 0;
    this.reading = null;
    this.editing = null;
    this.headingId = null;
    this.build();
    this.editor = new NoteEditor({ kernel, room: this.room, frame: this.frame, nameOf, ended: (how) => how !== 'left' && this.editButton.focus() });
    this.setUpDialogs();
    kernel.on('kernel.notes.changed', (change) => this.changed(change));
    kernel.on('kernel.notes.removed', ({ id }) => this.removed(id));
    kernel.onReady(() => this.load());
    document.addEventListener('qoqpit:appearance', () => this.redraw());
    document.addEventListener('visibilitychange', () => this.seenNow());
    main.addView({
      id: NOTE_VIEW,
      label: 'Chat and note',
      icon: 'notes',
      available: (session) => heldBy(this.notes, session).length > 0,
      sections: [main.chatRoom, this.room],
      shown: () => this.draw(true),
    });
  }

  build() {
    this.head = element('header', 'note-head');
    this.title = element('h2', 'note-title');
    this.about = element('p', 'note-about');
    this.editButton = button('Edit', () => this.startEdit());
    this.rename = button('Rename', () => this.startRename());
    this.detach = button('Detach', () => this.detachNote());
    const remove = button('Delete', () => this.askToDelete());
    remove.setAttribute('aria-haspopup', 'dialog');
    this.actions = element('div', 'note-actions');
    const pdf = pdfButton({ kernel: this.kernel, note: () => this.shown, say: (text) => showError(this.actionError, text) });
    this.actions.append(this.editButton, pdf, this.rename, this.detach, remove);
    this.actionError = element('p', 'error');
    this.actionError.setAttribute('role', 'alert');
    this.actionError.hidden = true;
    this.buildRename();
    this.head.append(this.title, this.renameForm, this.about, this.actions, this.actionError);
    this.frame = document.createElement('iframe');
    this.frame.className = 'note-frame';
    this.frame.setAttribute('sandbox', FRAME_SANDBOX);
    this.frame.referrerPolicy = 'no-referrer';
    new PictureViewer().watch(this.frame);
    this.failure = element('p', 'placeholder');
    this.failure.setAttribute('role', 'alert');
    this.failure.hidden = true;
    this.room.replaceChildren(this.head, this.frame, this.failure);
    this.history = new NoteHistory({ kernel: this.kernel, container: this.room, frame: this.frame, nameOf: this.nameOf, current: () => this.shown, back: () => this.redraw() });
    this.editButton.after(this.history.button);
    this.about.after(this.history.node);
  }

  buildRename() {
    this.renameForm = element('form', 'note-rename');
    this.renameForm.hidden = true;
    const field = element('label', 'field', 'Note title');
    this.renameInput = document.createElement('input');
    this.renameInput.type = 'text';
    field.append(this.renameInput);
    this.saveTitle = element('button', 'small primary', 'Save');
    this.saveTitle.type = 'submit';
    const actions = element('div', 'note-rename-actions');
    actions.append(this.saveTitle, button('Cancel', () => this.endRename(true)));
    this.renameForm.append(field, actions);
    this.renameForm.addEventListener('submit', (event) => {
      event.preventDefault();
      this.renameNote();
    });
    this.renameForm.addEventListener('keydown', (event) => {
      if (event.code === 'Escape') this.endRename(true);
    });
  }

  // Edit the note shown, from the version shown.
  startEdit() {
    if (this.shown !== null && this.shown.id === this.current()?.id) this.editor.start(this.shown);
  }

  startRename() {
    const note = this.current();
    this.editing = { id: note.id };
    showError(this.actionError);
    this.renameInput.value = note.title;
    this.renameInput.readOnly = this.saveTitle.disabled = false;
    this.renameForm.hidden = false;
    this.title.hidden = this.actions.hidden = true;
    this.renameInput.focus();
    this.renameInput.select();
  }

  endRename(focus = false) {
    this.editing = null;
    this.renameForm.hidden = true;
    this.title.hidden = this.actions.hidden = false;
    if (focus) this.rename.focus();
  }

  async renameNote() {
    const edit = this.editing;
    if (edit === null || this.saveTitle.disabled) return;
    const title = this.renameInput.value.trim();
    let problem = '';
    this.renameInput.readOnly = this.saveTitle.disabled = true;
    try {
      if (!title) throw new Error('Enter a note title.');
      await this.kernel.call('kernel.notes.rename', { id: edit.id, title });
    } catch (error) {
      problem = Array.isArray(error.data) ? error.data.map(({ msg }) => msg).join(' ') : errorText(error);
    }
    if (this.editing === edit) {
      const focused = this.renameForm.contains(document.activeElement) || document.activeElement === document.body;
      this.endRename(focused);
      showError(this.actionError, problem);
    }
  }

  async detachNote() {
    if (this.detach.getAttribute('aria-disabled') === 'true') return;
    const { id } = this.current();
    const session = this.session.id;
    showError(this.actionError);
    this.detach.setAttribute('aria-disabled', 'true');
    try {
      await this.kernel.call('kernel.notes.detach', { id, session });
    } catch (error) {
      if (this.session?.id === session && this.current()?.id === id) {
        showError(this.actionError, errorText(error));
      }
    } finally {
      this.detach.removeAttribute('aria-disabled');
    }
  }

  setUpDialogs() {
    this.attachButton.addEventListener('click', () => {
      if (this.session === null || this.picker.querySelector('form').hasAttribute('aria-busy')) return;
      this.drawPicker();
      this.openDialog(this.picker);
    });
    this.setUpDialog(this.picker, async (form) => {
      const id = form.elements.note.value;
      const session = this.session.id;
      if (!id) return;
      await this.kernel.call('kernel.notes.attach', { id, session });
      if (this.session?.id === session && this.notes.has(id) && !this.main.workspace.hidden) this.open(id);
    });
    this.setUpDialog(this.confirmation, async () => {
      await this.kernel.call('kernel.notes.delete', { id: this.deleting });
    });
  }

  setUpDialog(dialog, action) {
    const form = dialog.querySelector('form');
    const cancel = form.querySelector('.cancel');
    const submit = form.querySelector('[type="submit"]');
    cancel.addEventListener('click', () => dialog.close());
    dialog.addEventListener('cancel', (event) => {
      if (form.hasAttribute('aria-busy')) event.preventDefault();
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (!dialog.open || submit.disabled) return;
      showError(form.querySelector('.error'));
      form.setAttribute('aria-busy', 'true');
      submit.disabled = cancel.disabled = true;
      try {
        await action(form);
        dialog.close();
      } catch (error) {
        if (dialog.open) showError(form.querySelector('.error'), errorText(error));
      } finally {
        form.removeAttribute('aria-busy');
        submit.disabled = cancel.disabled = false;
        if (this.picker.open) this.drawPicker();
      }
    });
  }

  openDialog(dialog) {
    showError(dialog.querySelector('.error'));
    dialog.showModal();
  }

  drawPicker() {
    const form = this.picker.querySelector('form');
    const select = form.elements.note;
    const chosen = select.value;
    const choices = attachChoices(this.notes, this.session.id, this.nameOf);
    select.replaceChildren(...choices.map(({ id, label }) => new Option(label, id)));
    if (choices.some(({ id }) => id === chosen)) select.value = chosen;
    select.closest('.field').hidden = !choices.length;
    form.querySelector('.note-text').hidden = Boolean(choices.length);
    form.querySelector('[type="submit"]').disabled = !choices.length || form.hasAttribute('aria-busy');
  }

  // Ask to delete the note `id` from the session `from`, or with null from the list of
  // every note (note-list.js).
  askToDelete(id = this.current().id, from = this.session.id) {
    if (this.confirmation.querySelector('form').hasAttribute('aria-busy')) return;
    this.deleting = id;
    this.deletingFrom = from;
    this.drawConfirmation();
    this.openDialog(this.confirmation);
  }

  drawConfirmation() {
    const note = this.notes.get(this.deleting);
    const from = this.deletingFrom;
    if (from === null ? note === undefined : !note?.holders.includes(this.session?.id)) {
      this.confirmation.close();
      return;
    }
    this.confirmation.querySelector('h2').textContent = `Delete “${note.title}”?`;
    this.confirmation.querySelector('.lead').textContent = deleteDetail(note, from);
  }

  async load() {
    let notes;
    try {
      ({ notes } = await this.kernel.call('kernel.notes.list', {}));
    } catch {
      return; // The connection dropped; the next one reads again.
    }
    this.notes = new Map(notes.map((note) => [note.id, note]));
    this.refresh();
  }

  // Show the notes of `session`, or none for null.
  show(session) {
    if (this.session?.id !== session?.id) {
      this.picker.close();
      this.confirmation.close();
      this.resetHeading();
    }
    this.session = session;
    this.drawBar();
    this.draw();
  }

  // Open the note `id` of the chosen session in the view "note".
  open(id) {
    if (this.session === null) return;
    keepOpen(this.storage, this.session.id, id);
    this.drawBar();
    if (this.main.current?.id === NOTE_VIEW) this.draw();
    else this.main.choose(NOTE_VIEW);
  }

  changed({ note, change, session }) {
    const close = change === 'detached' && session === this.session?.id && this.hasOpen(note.id);
    this.notes.set(note.id, note);
    if (close) this.closeNote(note.id);
    this.refresh();
    if (opensItself({ note, change }, this.session)) this.open(note.id);
  }

  removed(id) {
    const close = this.hasOpen(id);
    this.notes.delete(id);
    forgetSeen(this.storage, id);
    if (this.shown?.id === id) this.shown = null;
    if (close) this.closeNote(id);
    this.refresh();
  }

  hasOpen(id) {
    return this.visible() && this.current()?.id === id;
  }

  closeNote(id) {
    const focus = document.activeElement;
    const confirming = this.confirmation.open && this.deleting === id;
    this.main.choose('chat');
    if (confirming) this.confirmation.close();
    if (confirming || this.room.contains(focus) || focus?.dataset.id === id) {
      this.attachButton.focus();
    }
  }

  refresh() {
    this.drawBar();
    this.main.draw();
    this.draw();
    if (this.confirmation.open) this.drawConfirmation();
    document.dispatchEvent(new Event(NOTES_DRAWN));
  }

  visible() {
    return !this.room.hidden && !this.main.workspace.hidden;
  }

  current() {
    if (this.session === null) return null;
    return openNote(heldBy(this.notes, this.session), readOpen(this.storage)[this.session.id]);
  }

  drawBar() {
    const held = heldBy(this.notes, this.session);
    const open = this.current();
    const seen = readSeen(this.storage);
    const focus = this.tabs.contains(document.activeElement) ? document.activeElement.dataset.id : null;
    this.bar.hidden = this.session === null;
    this.tabs.hidden = held.length === 0;
    const buttons = held.map((note) => {
      const button = element('button', 'tb note-tab');
      button.type = 'button';
      button.dataset.id = note.id;
      button.title = note.title;
      if (note === open) button.setAttribute('aria-current', 'true');
      button.append(icon('notes'), element('span', 'note-tab-title', note.title));
      if (unseen(note, seen)) {
        const mark = element('span', 'note-new');
        mark.setAttribute('aria-label', 'changed');
        mark.title = 'Changed since you last had it open';
        button.append(mark);
      }
      button.addEventListener('click', () => (this.hasOpen(note.id) ? this.main.choose('chat') : this.open(note.id)));
      return button;
    });
    this.tabs.replaceChildren(...buttons);
    if (focus) (buttons.find((button) => button.dataset.id === focus) ?? this.attachButton).focus();
    if (this.picker.open) this.drawPicker();
  }

  // Draw the open note when the view shows it: read again when it is not the version shown.
  // Another note is not left in the frame while the open one is read.
  draw(opening = false) {
    const note = this.current();
    if (!this.visible() || note === null) {
      this.resetHeading();
      return;
    }
    if (this.headingId !== note.id) this.resetHeading(note.id);
    this.renderHeading(note);
    const { shown } = this;
    if (shown?.id === note.id && shown.version >= note.version) {
      if (opening && shown.previous !== null && !unseen(shown, readSeen(this.storage))) {
        shown.previous = null;
        this.render();
      }
      this.seenNow();
      return;
    }
    if (this.reading?.id === note.id && this.reading.version === note.version) return;
    if (shown?.id !== note.id) this.clear();
    this.read(note, markBase(note, readSeen(this.storage)));
  }

  async read(note, base) {
    const ticket = ++this.ticket;
    this.reading = { id: note.id, version: note.version };
    const read = (version) => this.kernel.call('kernel.notes.get', version === null ? { id: note.id } : { id: note.id, version });
    let current;
    let before = null;
    try {
      [current, before] = await Promise.all([read(null), base === null ? null : read(base).catch(() => null)]);
    } catch (error) {
      if (ticket === this.ticket) {
        this.reading = null;
        this.fail(`The note could not be read: ${errorText(error)}`);
      }
      return;
    }
    if (ticket !== this.ticket) return;
    this.reading = null;
    if (this.current()?.id !== note.id) return;
    this.shown = { ...current, previous: before?.content ?? null };
    this.render();
    this.seenNow();
  }

  clear() {
    this.shown = null;
    this.frame.srcdoc = '';
  }

  resetHeading(id = null) {
    this.headingId = id;
    this.history.leave(false);
    this.editor.leave();
    this.endRename();
    showError(this.actionError);
  }

  render() {
    if (this.history.earlier) return this.history.render();
    const { shown } = this;
    const { name, tokens } = noteTheme();
    const { html } = noteDocument(shown.content, { previous: shown.previous, theme: name, tokens });
    this.frame.srcdoc = html;
    this.frame.hidden = false;
    this.failure.hidden = true;
  }

  renderHeading(note) {
    this.title.textContent = note.title;
    this.about.textContent = aboutLine(note, this.nameOf);
    this.frame.title = note.title;
  }

  redraw() {
    if (this.shown !== null) this.render();
  }

  fail(text) {
    this.failure.textContent = text;
    this.failure.hidden = false;
    this.frame.hidden = true;
  }

  // The person has the note shown open: its version counts as seen.
  seenNow() {
    if (this.shown === null || !this.visible() || document.visibilityState !== 'visible') return;
    if (this.current()?.id !== this.shown.id) return;
    keepSeen(this.storage, this.shown.id, this.shown.version);
    this.drawBar();
    document.dispatchEvent(new Event(NOTES_DRAWN));
  }
}

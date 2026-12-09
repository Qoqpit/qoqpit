// The notes of the chosen session: buttons in the head before its views, and the view "note",
// which shows the open one beside the chat in the same card, under its bar of one line
// (note-toolbar.js), in a frame that runs no script and loads nothing from another site,
// with what changed since the person last had it open marked and a banner that says who
// changed it. An open note is drawn again by itself when it is written, and Edit opens the
// person's editor in its place (note-editor.js). Text selected in it has the chat's bar of
// actions (note-selection.js), whose Comment quotes it in this session's message field. A
// session that holds no note says there what a note is for. On a telephone the note takes
// the whole card. The logic is in note-model.js and note-document.js.

import { noteDocument } from './note-document.js';
import { NoteEditor } from './note-editor.js';
import { NoteHistory } from './note-history.js';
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
import { NoteBar } from './note-bar.js';
import { NoteSelection } from './note-selection.js';
import { icon } from './icons.js';
import { noteTheme } from './note-theme.js';
import { ChangeBanner, element, noteEmpty } from './note-toolbar.js';
import { PictureViewer } from './picture-viewer.js';
import { errorText } from './sidebar.js';

export const NOTE_VIEW = 'note';
// Told on the document whenever the notes or the versions seen change.
export const NOTES_DRAWN = 'qoqpit:notes';
const FRAME_SANDBOX = 'allow-same-origin allow-popups allow-popups-to-escape-sandbox';
const MINUTE = 60000;
// A telephone, where the note takes the whole card in place of the chat.
const PHONE = '(max-width: 600px)';

function showError(line, text = '') {
  line.textContent = text;
  line.hidden = !text;
}

export class NotesView {
  // `sessions` has get(id), all() and names(), as the sidebar knows them; `newNote()` opens
  // the New note dialog for the session shown; `voice` is the page's speech (voice-view.js).
  constructor({ kernel, main, root, storage, sessions, voice, newNote = () => {} }) {
    this.kernel = kernel;
    this.voice = voice;
    this.main = main;
    this.storage = storage;
    this.sessions = sessions;
    this.newNote = newNote;
    this.nameOf = (id) => sessions.get(id)?.name ?? null;
    this.phone = window.matchMedia(PHONE);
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
    this.headingId = null;
    this.build();
    this.editor = new NoteEditor({ kernel, room: this.room, frame: this.frame, nameOf: this.nameOf, ended: (how) => this.editEnded(how) });
    this.setUpDialogs();
    kernel.on('kernel.notes.changed', (change) => this.changed(change));
    kernel.on('kernel.notes.removed', ({ id }) => this.removed(id));
    kernel.onReady(() => this.load());
    document.addEventListener('qoqpit:appearance', () => this.redraw());
    document.addEventListener('visibilitychange', () => this.seenNow());
    this.phone.addEventListener('change', () => this.main.draw());
    setInterval(() => this.visible() && this.current() && this.renderHeading(this.current()), MINUTE);
    const room = this.room;
    const phone = this.phone;
    main.addView({
      id: NOTE_VIEW,
      label: 'Chat and note',
      icon: 'notes',
      available: (session) => session !== null && !session.plain,
      get sections() {
        return phone.matches ? [room] : [main.chatRoom, room];
      },
      shown: () => this.draw(true),
    });
  }

  build() {
    this.head = new NoteBar(this);
    this.banner = new ChangeBanner(() => this.hideMarks());
    this.frame = document.createElement('iframe');
    this.frame.className = 'note-frame';
    this.frame.setAttribute('sandbox', FRAME_SANDBOX);
    this.frame.referrerPolicy = 'no-referrer';
    new PictureViewer().watch(this.frame);
    this.failure = element('p', 'placeholder');
    this.failure.setAttribute('role', 'alert');
    this.failure.hidden = true;
    this.empty = noteEmpty({ attach: () => this.openPicker(), create: () => this.newNote() });
    this.room.replaceChildren(this.head.node, this.banner.node, this.frame, this.failure, this.empty);
    this.selection = new NoteSelection({
      frame: this.frame,
      note: () => (this.visible() ? this.shown : null),
      session: () => this.session,
      editing: () => this.editor?.open ?? false,
      // On a telephone the note takes the chat's place: Comment goes back to the chat.
      reveal: () => this.phone.matches && this.main.choose('chat'),
    });
    this.history = new NoteHistory({ kernel: this.kernel, container: this.room, frame: this.frame, sessions: this.sessions, current: () => this.shown, back: () => this.redraw() });
    this.head.hold(this.history);
  }

  // Edit the note shown, from the version shown; Edit, History and PDF wait meanwhile.
  startEdit() {
    if (this.shown === null || this.shown.id !== this.current()?.id) return;
    this.selection.hide();
    this.editor.start(this.shown);
    this.head.wait(true);
    this.banner.show(null);
  }

  editEnded(how) {
    this.head.wait(false);
    if (this.shown !== null) this.drawBanner();
    if (how !== 'left') this.head.edit.focus();
  }

  // The Attach a note dialog, from the head's paperclip, the title's menu or an empty note.
  openPicker() {
    if (this.session === null || this.picker.querySelector('form').hasAttribute('aria-busy')) return;
    this.drawPicker();
    this.openDialog(this.picker);
  }

  setUpDialogs() {
    this.attachButton.addEventListener('click', () => this.openPicker());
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
    // Opened from a menu, whose row is gone: the focus goes back to the note's bar.
    dialog.addEventListener('close', () => {
      if (document.activeElement !== document.body) return;
      const shown = this.visible() && this.current() !== null;
      (shown ? (dialog === this.picker ? this.head.title : this.head.more) : this.attachButton).focus();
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
      this.selection.hide();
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
    if (confirming || this.room.contains(focus) || focus?.dataset.id === id || focus === document.body) {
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
    this.room.classList.toggle('note-none', note === null);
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
    // A newer version read while the note is open was written while the person read it.
    const whileRead = !opening && shown?.id === note.id;
    if (shown?.id !== note.id) this.clear();
    this.read(note, markBase(note, readSeen(this.storage)), whileRead);
  }

  async read(note, base, whileRead = false) {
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
    this.shown = { ...current, previous: before?.content ?? null, whileRead };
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
    this.head.endRename();
    this.head.showError();
  }

  render() {
    if (this.history.earlier) return this.history.render();
    const { shown } = this;
    const { name, tokens } = noteTheme();
    const { html, marked } = noteDocument(shown.content, { previous: shown.previous, theme: name, tokens });
    shown.marked = marked > 0;
    this.frame.srcdoc = html;
    this.frame.hidden = false;
    this.failure.hidden = true;
    this.drawBanner();
  }

  // The banner while the note shown has its changes marked, not while it is edited.
  drawBanner() {
    const { shown } = this;
    const marked = shown?.marked && !this.editor.open && !this.history.earlier;
    this.banner.show(marked ? shown : null, this.nameOf, shown?.whileRead);
  }

  // Hide marks: the note shown again without them.
  hideMarks() {
    if (this.shown === null) return;
    this.shown.previous = null;
    this.render();
    this.head.edit.focus();
  }

  renderHeading(note) {
    this.head.draw(note);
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

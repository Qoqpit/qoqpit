// The notes of the chosen session: listed in the bar above its views, and the view "note",
// which shows the open one beside the chat in a frame that runs no script and loads nothing
// from another site, with what changed since the person last had it open marked. An open
// note is drawn again by itself when it is written. The logic is in note-model.js and
// note-document.js.

import { noteDocument } from './note-document.js';
import {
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
import { themeOf, tokenNames } from './screen-host.js';
import { errorText } from './sidebar.js';

export const NOTE_VIEW = 'note';
const FRAME_SANDBOX = 'allow-popups allow-popups-to-escape-sandbox';

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// The line under a note's title: its version, who wrote it and when.
export function aboutLine(note, nameOf) {
  const writer = note.writer === null ? 'another client' : nameOf(note.writer) ?? 'a removed session';
  const when = new Date(note.updated).toLocaleString();
  return `Version ${note.version} · written by ${writer} · ${when}`;
}

export class NotesView {
  // `nameOf` gives a session's name by its id.
  constructor({ kernel, main, root, storage, nameOf = () => null }) {
    this.kernel = kernel;
    this.main = main;
    this.storage = storage;
    this.nameOf = nameOf;
    this.bar = root.querySelector('#notes');
    this.room = root.querySelector('#note');
    this.notes = new Map();
    this.session = null;
    this.shown = null;
    this.ticket = 0;
    this.reading = null;
    this.build();
    kernel.on('kernel.notes.changed', (change) => this.changed(change));
    kernel.on('kernel.notes.removed', ({ id }) => this.removed(id));
    kernel.onReady(() => this.load());
    document.addEventListener('qoqpit:appearance', () => this.redraw());
    document.addEventListener('visibilitychange', () => this.seenNow());
    main.addView({
      id: NOTE_VIEW,
      label: 'Note',
      available: (session) => heldBy(this.notes, session).length > 0,
      sections: [main.chatRoom, this.room],
      shown: () => this.draw(true),
    });
  }

  build() {
    this.head = element('header', 'note-head');
    this.title = element('h2', 'note-title');
    this.about = element('p', 'note-about');
    this.head.append(this.title, this.about);
    this.frame = document.createElement('iframe');
    this.frame.className = 'note-frame';
    this.frame.setAttribute('sandbox', FRAME_SANDBOX);
    this.frame.referrerPolicy = 'no-referrer';
    this.failure = element('p', 'placeholder');
    this.failure.setAttribute('role', 'alert');
    this.failure.hidden = true;
    this.room.replaceChildren(this.head, this.frame, this.failure);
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

  changed({ note, change }) {
    this.notes.set(note.id, note);
    this.refresh();
    if (opensItself({ note, change }, this.session)) this.open(note.id);
  }

  removed(id) {
    this.notes.delete(id);
    forgetSeen(this.storage, id);
    if (this.shown?.id === id) this.shown = null;
    this.refresh();
  }

  refresh() {
    this.drawBar();
    this.main.draw();
    this.draw();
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
    this.bar.hidden = held.length === 0;
    this.bar.replaceChildren(...held.map((note) => {
      const button = element('button', 'note-tab');
      button.type = 'button';
      button.dataset.id = note.id;
      button.title = note.title;
      if (note === open) button.setAttribute('aria-current', 'true');
      button.append(element('span', 'note-tab-title', note.title));
      if (unseen(note, seen)) {
        const mark = element('span', 'note-new');
        mark.setAttribute('aria-label', 'changed');
        mark.title = 'Changed since you last had it open';
        button.append(mark);
      }
      button.addEventListener('click', () => this.open(note.id));
      return button;
    }));
  }

  // Draw the open note when the view shows it: read again when it is not the version shown.
  // Another note is not left in the frame while the open one is read.
  draw(opening = false) {
    const note = this.current();
    if (!this.visible() || note === null) return;
    const { shown } = this;
    if (shown?.id === note.id && shown.version >= note.version) {
      if (opening && shown.previous !== null && !unseen(shown, readSeen(this.storage))) {
        shown.previous = null;
        this.render();
      } else {
        this.renderHeading();
      }
      this.seenNow();
      return;
    }
    if (this.reading?.id === note.id && this.reading.version === note.version) return;
    if (shown !== null && shown.id !== note.id) this.clear(note);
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

  clear(note) {
    this.shown = null;
    this.title.textContent = note.title;
    this.about.textContent = '';
    this.frame.srcdoc = '';
  }

  render() {
    const { shown } = this;
    const names = tokenNames(document.styleSheets);
    const { name, tokens } = themeOf(document.documentElement, names, getComputedStyle(document.documentElement));
    const { html } = noteDocument(shown.content, { previous: shown.previous, theme: name, tokens });
    this.renderHeading();
    this.frame.srcdoc = html;
    this.frame.hidden = false;
    this.failure.hidden = true;
  }

  renderHeading() {
    const note = this.current();
    const { shown } = this;
    const heading = note?.id === shown.id && note.version === shown.version ? note : shown;
    this.title.textContent = heading.title;
    this.about.textContent = aboutLine(heading, this.nameOf);
    this.frame.title = heading.title;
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
  }
}

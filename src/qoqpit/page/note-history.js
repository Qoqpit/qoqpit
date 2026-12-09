// History in a note's bar, beside the chat (notes.js) and on the note's own page
// (note-page.js): the note's kept versions, newest first, in the Versions popover, each row
// with who wrote it, their mark and when, the current one chosen and labelled; one chosen is
// shown in
// place of the note, marked as an earlier version, with what differs from the current one
// marked the way the last change is; Back to the current note leaves it, and Restore makes
// it the newest version, written by the person, through kernel.notes.restore, which names
// the version shown as current when the history was opened and is refused when the note
// has moved on since.

import { Menu } from './menu.js';
import { noteDocument } from './note-document.js';
import { writerName } from './note-list-model.js';
import { pdfButton } from './note-pdf.js';
import { noteTheme } from './note-theme.js';
import { agoWords, toolButton, writerMark, writerWords } from './note-toolbar.js';
import { errorText } from './sidebar.js';

const SHOWN = 'note-earlier-shown';

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, className, action) {
  const control = element('button', className, text);
  control.type = 'button';
  control.addEventListener('click', action);
  return control;
}

// When a version was written, short enough for a row of the menu.
export function shortTime(at) {
  return new Date(at).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

// One kept version as the history says it: its number, who wrote it and when.
export function versionLine(version, nameOf) {
  return `Version ${version.version} · ${writerName(version, nameOf)} · ${shortTime(version.written)}`;
}

// The popover's rows for the kept versions, given oldest first: under its heading, newest
// first, who wrote each with `markOf(version)` before it and when under it, the current one
// chosen and labelled Current, and every other choosing itself.
export function historyRows(versions, nameOf, choose, markOf = () => null) {
  const rows = [...versions].reverse().map((version, index) => ({
    label: writerWords(version, nameOf),
    description: agoWords(version.written),
    mark: markOf(version),
    value: index === 0 ? 'Current' : null,
    current: index === 0,
    action: () => choose(version.version),
  }));
  return [{ heading: 'Versions' }, ...rows, ...(rows.length > 1 ? [] : [{ text: 'No earlier version is kept yet.' }])];
}

export class NoteHistory {
  // `container` holds the note's bar and frame; `sessions` has get(id) and names(), as the
  // sidebar knows them; `current()` gives the note shown, with its content, or null; `back()`
  // draws it again in the frame.
  constructor({ kernel, container, frame, sessions, current, back }) {
    Object.assign(this, { kernel, container, frame, sessions, current, back });
    this.nameOf = (id) => sessions.get(id)?.name ?? null;
    this.earlier = null;
    this.seen = null;
    this.ticket = 0;
    this.menu = new Menu(document.body);
    this.menu.node.classList.add('note-versions');
    this.button = toolButton('history', 'History', () => this.list());
    this.button.setAttribute('aria-haspopup', 'menu');
    this.strip = element('div', 'note-earlier');
    this.strip.setAttribute('role', 'region');
    this.strip.setAttribute('aria-label', 'Earlier version');
    this.strip.hidden = true;
    this.about = element('p', 'note-earlier-about');
    this.restoreButton = button('Restore this version', 'small primary', () => this.restore());
    const leave = button('Back to the current note', 'small ghost', () => this.leave());
    const actions = element('div', 'note-earlier-actions');
    actions.append(this.restoreButton, pdfButton({ kernel, note: () => this.earlier, say: (text) => this.showError(text) }), leave);
    this.error = element('p', 'error');
    this.error.setAttribute('role', 'alert');
    this.error.hidden = true;
    this.strip.append(this.about, actions);
    // What the host puts under the note's title: the earlier version's strip and the line
    // that says why the history or a restore failed.
    this.node = element('div', 'note-history');
    this.node.append(this.strip, this.error);
    this.strip.addEventListener('keydown', (event) => {
      if (event.code === 'Escape') this.leave();
    });
  }

  // The Versions popover, under History's button or, on a telephone, under More.
  async list(anchor = this.button) {
    const note = this.current();
    if (note === null) return;
    const ticket = ++this.ticket;
    let versions;
    try {
      ({ versions } = await this.kernel.call('kernel.notes.versions', { id: note.id }));
    } catch (error) {
      if (ticket === this.ticket) this.showError(`The history could not be read: ${errorText(error)}`);
      return;
    }
    if (ticket !== this.ticket || this.current()?.id !== note.id) return;
    const choose = (version) => (version === note.version ? this.leave() : this.show(note, version));
    const items = historyRows(versions, this.nameOf, choose, (version) => writerMark(version, this.sessions));
    this.menu.show({ anchor, label: `Versions of “${note.title}”`, items, end: true });
  }

  // Show the version `version` of `seen`, the note as it was shown when its history was
  // opened, in place of it. That version stays the one it is marked against and the one a
  // restore names as current, whatever is written meanwhile.
  async show(seen, version) {
    const { id } = seen;
    const ticket = ++this.ticket;
    let read;
    try {
      read = await this.kernel.call('kernel.notes.get', { id, version });
    } catch (error) {
      if (ticket === this.ticket) this.showError(`That version could not be read: ${errorText(error)}`);
      return;
    }
    if (ticket !== this.ticket || this.current()?.id !== id) return;
    this.earlier = read;
    this.seen = seen;
    this.showError('');
    const says = ` · ${versionLine(read, this.nameOf)}. Marks show how it differs from the current note.`;
    this.about.replaceChildren(element('strong', '', 'Earlier version'), says);
    this.strip.hidden = false;
    this.container.classList.add(SHOWN);
    this.render();
    this.restoreButton.focus();
  }

  // Draw the earlier version in the frame, marked against the version seen as current.
  render() {
    const { name, tokens } = noteTheme();
    const previous = this.seen.content;
    this.frame.srcdoc = noteDocument(this.earlier.content, { previous, theme: name, tokens }).html;
    this.frame.title = `${this.earlier.title}, version ${this.earlier.version}`;
    this.frame.hidden = false;
  }

  async restore() {
    const { earlier, seen } = this;
    if (earlier === null || this.restoreButton.disabled) return;
    this.restoreButton.disabled = true;
    this.showError('');
    try {
      await this.kernel.call('kernel.notes.restore', { id: earlier.id, version: earlier.version, base: seen.version });
      if (this.earlier === earlier) this.leave();
    } catch (error) {
      if (this.earlier === earlier) this.showError(`Not restored: ${error.data?.reason ?? errorText(error)}`);
    } finally {
      this.restoreButton.disabled = false;
    }
  }

  // Show the current note again; `asked` false when the person did not ask for it, as when
  // the view, the note or the session changes, which leaves the focus where it is.
  leave(asked = true) {
    this.ticket += 1;
    this.menu.close(false);
    const was = this.earlier !== null;
    this.earlier = null;
    this.seen = null;
    this.strip.hidden = true;
    this.container.classList.remove(SHOWN);
    this.showError('');
    if (!was) return;
    this.back();
    if (asked) this.button.focus();
  }

  showError(text) {
    this.error.textContent = text;
    this.error.hidden = !text;
  }
}

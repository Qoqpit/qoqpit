// New note in the menu of a session's head (head-menu.js): the person types a title and the
// note starts empty under it, theirs, held by the session, whose agent is told it exists and
// writes it from there. The new note opens beside the chat.

import { startedContent } from './note-edit-model.js';
import { errorText } from './sidebar.js';

export class NewNote {
  // `notes` is the NotesView: the session shown and where a note opens; `opener` is the
  // button the focus goes back to when the dialog closes on nothing else.
  constructor({ kernel, root, notes, opener }) {
    this.kernel = kernel;
    this.notes = notes;
    this.dialog = root.querySelector('#new-note-dialog');
    this.form = this.dialog.querySelector('form');
    this.title = this.form.elements.title;
    this.detail = this.form.querySelector('.lead');
    this.error = this.form.querySelector('.error');
    this.submit = this.form.querySelector('[type="submit"]');
    this.cancel = this.form.querySelector('.cancel');
    this.dialog.addEventListener('close', () => {
      if (!document.activeElement || document.activeElement === document.body) opener?.focus();
    });
    this.cancel.addEventListener('click', () => this.dialog.close());
    this.dialog.addEventListener('cancel', (event) => {
      if (this.busy) event.preventDefault();
    });
    this.form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.create();
    });
  }

  get busy() {
    return this.form.hasAttribute('aria-busy');
  }

  show() {
    const { session } = this.notes;
    if (session === null || this.busy) return;
    this.form.reset();
    this.showError('');
    this.detail.textContent = `${session.name} holds the new note, and its agent is told it exists.`;
    this.dialog.showModal();
    this.title.focus();
  }

  showError(text) {
    this.error.textContent = text;
    this.error.hidden = !text;
  }

  async create() {
    const title = this.title.value.trim();
    const session = this.notes.session?.id;
    if (!this.dialog.open || this.busy || session === undefined) return;
    if (!title) {
      this.showError('Enter a note title.');
      return;
    }
    this.showError('');
    this.form.setAttribute('aria-busy', 'true');
    this.submit.disabled = this.cancel.disabled = true;
    try {
      const note = await this.kernel.call('kernel.notes.create', { title, content: startedContent(title), session, person: true });
      this.dialog.close();
      if (this.notes.session?.id === session) this.notes.open(note.id);
    } catch (error) {
      if (this.dialog.open) this.showError(Array.isArray(error.data) ? error.data.map(({ msg }) => msg).join(' ') : errorText(error));
    } finally {
      this.form.removeAttribute('aria-busy');
      this.submit.disabled = this.cancel.disabled = false;
    }
  }
}

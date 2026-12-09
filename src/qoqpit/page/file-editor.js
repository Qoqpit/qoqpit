// The editor of a text file in the Files panel, in place of the file's view (file-view.js),
// opened only by Edit in the file's head: the text in the code font with its line numbers,
// Markdown as its source; in the head the unsaved mark, Cancel and Save, and under the text
// the keys. The note editor (note-editor.js) is its model: the save key saves, Esc cancels
// after asking when something changed, and a save refused because the file changed on disk
// asks whether to keep the person's version or read the other.
//
// In a panel too narrow for the tree beside the file, a telephone's included, it takes the
// panel without the tree, with Back. A save names the `modified` of the file as it was read
// (`base`). An edit left open, by another file or session, or by Back, is kept as a draft
// (file-edit-model.js) and given back when the file opens again; leaving the page with one
// asks first. Each opening is an edit of its own: the answer to a save acts only on the edit
// it was made from, and one that comes after the person left it settles their draft.

import { addCloseButton } from './dialogs.js';
import { icon } from './icons.js';
import {
  changedOnDisk,
  conflictText,
  draftKey,
  editableText,
  fileDrafts,
  savedText,
  unsavedEdits,
} from './file-edit-model.js';
import { isMarkdown, nameOf, parentOf } from './files-model.js';
import { isMac } from './shortcut-keys.js';

const WRITE = 'kernel.sessions.files.write';
const editors = new Set();
let dialogs = 0;

// Leaving the page with an unsaved edit asks first.
window.addEventListener('beforeunload', (event) => {
  if (!unsavedEdits([...editors].some((editor) => editor.changed()))) return;
  event.preventDefault();
  event.returnValue = '';
});

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, className, action) {
  const control = element('button', className, text);
  control.type = 'button';
  control.addEventListener('click', action);
  return control;
}

function sentence(error) {
  const why = String(error.reason ?? error.message ?? 'it could not be written');
  return /[.!?]$/.test(why) ? why : `${why}.`;
}

// A dialog of the editor's, with its title and lead line and the page's close button.
function dialog(name, form) {
  const box = element('dialog', `dialog ${name}`);
  const title = element('h2', '');
  title.id = `${name}-title-${(dialogs += 1)}`;
  box.setAttribute('aria-labelledby', title.id);
  const lead = element('p', 'lead');
  form.method = 'dialog';
  form.prepend(title, lead);
  box.append(form);
  addCloseButton(box);
  document.body.append(box);
  return { box, title, lead };
}

// A draft left by an edit whose save was answered after the person left it: gone when it
// holds only what was saved, else based on the saved file.
function settleDraft(key, value, written) {
  const draft = fileDrafts.get(key);
  if (draft === undefined) return;
  if (draft.text === value) fileDrafts.delete(key);
  else fileDrafts.set(key, { ...draft, base: written.modified, original: value });
}

export class FileEditor {
  // `ended(outcome, saved)` is told when it closes: 'saved' with { text, written },
  // 'cancelled', 'dropped' (the person read the file on disk), 'back' or 'left'.
  constructor({ kernel, ended }) {
    Object.assign(this, { kernel, ended });
    this.file = null;
    this.edit = null;
    this.saving = null;
    this.mod = isMac() ? '⌘' : 'Ctrl';
    this.build();
    this.buildDiscard();
    this.buildConflict();
    editors.add(this);
  }

  get open() {
    return this.file !== null;
  }

  get path() {
    return this.file?.path ?? null;
  }

  build() {
    this.node = element('div', 'file-editor');
    this.node.addEventListener('keydown', (event) => this.key(event));
    const head = element('div', 'file-head file-edit-head');
    const back = button('', 'icon file-edit-back', () => this.leave('back'));
    back.append(icon('back'));
    back.title = 'Back to the files';
    back.setAttribute('aria-label', back.title);
    this.title = element('div', 'file-title');
    this.state = element('span', 'file-edit-state');
    this.state.setAttribute('role', 'status');
    this.changedMark = element('span', 'file-changed file-edit-changed');
    this.changedMark.append(element('span', 'file-changed-text', 'Changed'));
    this.changedMark.title = 'Changed on disk since you started editing';
    this.changedMark.hidden = true;
    this.cancelButton = button('Cancel', 'small file-edit-cancel', () => this.cancel());
    this.cancelButton.title = 'Cancel (Esc)';
    this.saveButton = button('Save', 'small primary file-edit-save', () => this.save());
    this.saveButton.title = `Save (${this.mod}${isMac() ? '' : '+'}S)`;
    head.append(back, this.title, this.state, this.changedMark, this.cancelButton, this.saveButton);
    this.hint = element('p', 'file-edit-hint', 'Your unsaved changes are back.');
    this.hint.setAttribute('role', 'status');
    this.error = element('p', 'files-error file-edit-error');
    this.error.setAttribute('role', 'alert');
    const body = element('div', 'file-edit');
    this.lines = element('pre', 'file-lines file-edit-lines');
    this.lines.setAttribute('aria-hidden', 'true');
    this.text = element('textarea', 'file-edit-text');
    Object.assign(this.text, { spellcheck: false, wrap: 'off', autocomplete: 'off' });
    this.text.setAttribute('autocapitalize', 'off');
    this.text.addEventListener('input', () => this.typed());
    this.text.addEventListener('scroll', () => {
      this.lines.scrollTop = this.text.scrollTop;
    });
    body.append(this.lines, this.text);
    const keys = element('p', 'file-edit-keys');
    keys.append(element('kbd', '', `${this.mod} S`), ' save · ', element('kbd', '', 'Esc'), ' cancel');
    this.node.append(head, this.hint, this.error, body, keys);
  }

  buildDiscard() {
    const form = element('form', '');
    const keep = button('Keep editing', 'cancel', () => this.discard.box.close());
    keep.autofocus = true;
    const sure = element('button', 'danger', 'Discard');
    sure.type = 'submit';
    const actions = element('div', 'actions');
    actions.append(keep, sure);
    form.append(actions);
    this.discard = dialog('file-discard', form);
    this.discard.title.textContent = 'Discard your changes?';
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.discard.box.close();
      this.close('cancelled');
    });
    this.discard.box.addEventListener('close', () => this.file !== null && this.focus());
  }

  buildConflict() {
    const form = element('form', '');
    const choices = element('div', 'file-choices');
    choices.setAttribute('role', 'radiogroup');
    for (const [value, name, about] of [
      ['keep', 'Keep mine', 'Saves your version over the one on disk'],
      ['read', 'Read the other', 'Shows the file as it is now; your changes are dropped'],
    ]) {
      const choice = element('label', 'file-choice');
      const input = element('input', '');
      Object.assign(input, { type: 'radio', name: 'choice', value });
      choice.append(input, element('span', 'file-choice-name', name), element('span', 'file-choice-about', about));
      choices.append(choice);
    }
    const cancel = button('Cancel', 'cancel', () => this.conflict.box.close());
    const go = element('button', 'primary', 'Go on');
    go.type = 'submit';
    const actions = element('div', 'actions');
    actions.append(cancel, go);
    form.append(choices, actions);
    this.conflict = dialog('file-conflict', form);
    this.choiceForm = form;
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const keep = form.elements.choice.value === 'keep';
      this.conflict.box.close();
      if (keep) this.save(this.newer);
      else this.close('dropped');
    });
    this.conflict.box.addEventListener('close', () => this.file !== null && this.focus());
  }

  // Edit the file `content` of the session `session`, from its draft when one is kept;
  // false for a file that cannot be edited.
  start(session, content) {
    const editable = editableText(content);
    if (editable === null) return false;
    if (this.file !== null) this.leave();
    const key = draftKey(session, content.path);
    const draft = fileDrafts.get(key);
    fileDrafts.delete(key);
    this.file = { session, path: content.path, key, form: draft?.form ?? editable.form };
    this.edit = {};
    this.saving = null;
    this.busy(false);
    this.base = draft?.base ?? content.modified;
    this.original = draft?.original ?? editable.text;
    this.text.value = draft?.text ?? editable.text;
    this.text.setAttribute('aria-label', `Edit ${content.path}`);
    this.hint.hidden = draft === undefined;
    this.error.hidden = true;
    this.changedMark.hidden = true;
    this.title.title = content.path;
    this.title.replaceChildren(element('span', 'file-name', nameOf(content.path)));
    const folder = parentOf(content.path);
    if (folder) this.title.append(element('span', 'file-folder', folder));
    this.drawLines();
    this.drawState();
    return true;
  }

  focus() {
    this.text.focus({ preventScroll: true });
  }

  // Whether the text differs from the file as the edit began.
  changed() {
    return this.file !== null && this.text.value !== this.original;
  }

  typed() {
    this.drawLines();
    this.drawState();
  }

  drawLines() {
    const count = this.text.value.split('\n').length;
    if (count === this.count) return;
    this.count = count;
    this.lines.textContent = Array.from({ length: count }, (_, index) => index + 1).join('\n');
    this.lines.scrollTop = this.text.scrollTop;
  }

  // The head's state: the unsaved mark while something changed, else Editing; for Markdown,
  // that its source is edited.
  drawState() {
    const unsaved = this.changed();
    this.state.classList.toggle('unsaved', unsaved);
    const parts = unsaved
      ? [element('span', 'file-edit-dot'), 'Unsaved', element('span', 'file-edit-more', ' changes')]
      : ['Editing'];
    if (isMarkdown(this.file.path)) parts.push(element('span', 'file-edit-more', ' · Markdown source'));
    this.state.replaceChildren(...parts);
  }

  // Mark the file as changed on disk since it was read, or not.
  mark(changed) {
    this.changedMark.hidden = !changed;
  }

  key(event) {
    if ((event.metaKey || event.ctrlKey) && !event.altKey && event.code === 'KeyS') {
      event.preventDefault();
      this.save();
    } else if (event.code === 'Escape' && !event.defaultPrevented) {
      event.preventDefault();
      this.cancel();
    }
  }

  // Save the text in place of the file's, based on `base`; the answer comes back to this
  // edit only.
  async save(base = this.base) {
    const edit = this.edit;
    if (this.file === null || this.saving === edit) return;
    if (!this.changed()) {
      this.close('cancelled');
      return;
    }
    const { session, path, key, form } = this.file;
    const value = this.text.value;
    this.saving = edit;
    this.busy(true);
    try {
      const text = savedText(value, form);
      const written = await this.kernel.call(WRITE, { id: session, path, text, base });
      if (this.edit === edit && this.text.value === value) {
        this.close('saved', { text, written });
      } else if (this.edit === edit || this.file?.key === key) {
        // The person wrote on while it was saved, or opened it again: the edit stays, on
        // the saved file.
        Object.assign(this, { base: written.modified, original: value });
        this.hint.hidden = true;
        this.drawState();
      } else {
        settleDraft(key, value, written);
      }
    } catch (error) {
      if (this.edit === edit) this.refused(error);
    } finally {
      if (this.saving === edit) {
        this.saving = null;
        this.busy(false);
      }
    }
  }

  refused(error) {
    // The keyboard goes back to the text, from a Save turned off while it saved.
    this.focus();
    const modified = changedOnDisk(error);
    if (modified === null) {
      this.error.textContent = `The file was not saved: ${sentence(error)}`;
      this.error.hidden = false;
      return;
    }
    this.newer = modified;
    this.conflict.title.textContent = `${nameOf(this.file.path)} changed on disk`;
    this.conflict.lead.textContent = conflictText(modified);
    this.choiceForm.elements.choice.value = 'keep';
    this.conflict.box.showModal();
  }

  busy(on) {
    this.saveButton.disabled = on;
    if (on) this.error.hidden = true;
  }

  cancel() {
    if (this.file === null || this.discard.box.open || this.conflict.box.open) return;
    if (!this.changed()) {
      this.close('cancelled');
      return;
    }
    this.discard.lead.textContent = `What you changed in ${nameOf(this.file.path)} is not saved.`;
    this.discard.box.showModal();
  }

  // Close the editor where the person went elsewhere, keeping what changed as a draft.
  leave(outcome = 'left') {
    if (this.file === null) return;
    if (this.changed()) {
      const { key, form } = this.file;
      fileDrafts.set(key, { text: this.text.value, base: this.base, form, original: this.original });
    }
    this.close(outcome);
  }

  close(outcome, saved) {
    if (this.file === null) return;
    this.file = null;
    this.edit = null;
    this.count = undefined;
    for (const { box } of [this.discard, this.conflict]) if (box.open) box.close();
    this.text.value = '';
    this.node.remove();
    this.ended(outcome, saved);
  }
}

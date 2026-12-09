// The person's editor of a note, in place of the note where it is shown: beside a session's
// chat (notes.js) and on the note's own page (note-page.js). Edit in the note's bar opens it;
// a click in the note never does. A formatting bar of one line under the note's bar formats
// the text and ends with Editing, Cancel and Save; the save key saves and Esc cancels, after
// asking when something changed.
//
// The note is edited in a frame of its own, apart from the read frame, which stays as it is.
// The editing frame is sandboxed too: no script runs in it and it loads nothing from
// another site (its own policy, as the read frame's), but it is of the page's origin, so
// that the page can edit its body; pasted or dropped text comes in as plain text. What is
// saved is the content without what the editor added (note-edit-model.js), and the kernel
// refuses it, as it refuses an agent's write, when it holds anything the read frame forbids.
//
// A save names the version the edit began from. When the note moved on meanwhile, the
// editor says who wrote the newer version and lets the person keep theirs as the newest or
// drop it and read the other. An edit left open, by another note or session, is kept as a
// draft and given back when the person edits the note again. Each opening of the editor is
// an edit of its own: the answer to a save acts only on the edit it was made from, so that
// a late answer never closes or marks the note the person edits now.

import { addCloseButton } from './dialogs.js';
import { icon } from './icons.js';
import {
  conflictText,
  drafts,
  editStyle,
  editedContent,
  editingDocument,
  isWhole,
  linkAddress,
  movedTo,
} from './note-edit-model.js';
import { writerName } from './note-list-model.js';
import { noteTheme } from './note-theme.js';
import { isMac } from './shortcut-keys.js';
import { errorText } from './sidebar.js';

const SANDBOX = 'allow-same-origin';
let active = null;
let editors = 0;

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

// A save of note `id` from `base` was kept as `version` after the person left its edit:
// the draft they left holds what was saved, and goes when it holds nothing more, or is
// based on the saved version when they changed more after saving; an edit open again from
// that draft is based on the saved version too.
function settleDraft(id, base, content, version) {
  const draft = drafts.get(id);
  if (draft === undefined || draft.base !== base) return;
  const same = draft.content === content;
  if (same) drafts.delete(id);
  else drafts.set(id, { ...draft, base: version });
  if (active?.from !== draft || active.base !== base) return;
  active.base = version;
  if (same) {
    active.restored = false;
    active.hint.hidden = true;
  }
}

function appearance() {
  const { name, tokens } = noteTheme();
  return { theme: name, tokens };
}

// The toolbar's tools: { label, icon or text, key, run(editor) }, in groups.
function tools() {
  const mod = isMac() ? '⌘' : 'Ctrl+';
  const shift = isMac() ? '⇧⌘' : 'Ctrl+Shift+';
  return [
    [
      { label: 'Undo', icon: 'undo', key: `${mod}Z`, run: (editor) => editor.act('undo') },
      { label: 'Redo', icon: 'redo', key: `${shift}Z`, run: (editor) => editor.act('redo') },
    ],
    [
      { label: 'Heading', text: 'H2', run: (editor) => editor.act('formatBlock', 'h2') },
      { label: 'Subheading', text: 'H3', run: (editor) => editor.act('formatBlock', 'h3') },
      { label: 'Paragraph', icon: 'paragraph', run: (editor) => editor.act('formatBlock', 'p') },
      { label: 'Bold', icon: 'bold', key: `${mod}B`, run: (editor) => editor.act('bold') },
      { label: 'Italic', icon: 'italic', key: `${mod}I`, run: (editor) => editor.act('italic') },
      { label: 'Bulleted list', icon: 'bullets', run: (editor) => editor.act('insertUnorderedList') },
      { label: 'Numbered list', icon: 'numbers', run: (editor) => editor.act('insertOrderedList') },
      { label: 'Link', icon: 'link', run: (editor) => editor.openLink() },
    ],
  ];
}

export class NoteEditor {
  // `room` shows the note in its read frame `frame`, which the editor stands in for while
  // it is open; `nameOf` names a session by its id; `ended(outcome)` is told when it closes:
  // 'saved', 'cancelled', 'dropped' (the person read the other version) or 'left'.
  constructor({ kernel, room, frame, nameOf, ended }) {
    Object.assign(this, { kernel, room, frame, nameOf, ended });
    this.note = null;
    this.edit = null;
    this.saving = null;
    this.build();
    this.buildDiscard();
    document.addEventListener('qoqpit:appearance', () => this.restyle());
  }

  get open() {
    return this.note !== null;
  }

  build() {
    this.node = element('div', 'note-editor');
    this.node.addEventListener('keydown', (event) => this.key(event));
    this.bar = element('div', 'note-edit-bar');
    this.bar.setAttribute('role', 'toolbar');
    this.bar.addEventListener('keydown', (event) => this.moveInBar(event));
    const groups = tools().map((group) => {
      const part = element('div', 'note-edit-group');
      part.append(...group.map((tool) => this.tool(tool)));
      return part;
    });
    const formatting = element('div', 'note-edit-tools');
    formatting.append(...groups);
    const mod = isMac() ? '⌘' : 'Ctrl+';
    this.cancelButton = button('Cancel', 'small', () => this.cancel());
    this.cancelButton.title = 'Cancel (Esc)';
    this.saveButton = button('Save', 'small primary', () => this.save());
    this.saveButton.title = `Save (${mod}S)`;
    const mode = element('span', 'note-edit-mode');
    mode.append(icon('pen'), 'Editing');
    const end = element('div', 'note-edit-end');
    end.append(mode, this.cancelButton, this.saveButton);
    this.bar.append(formatting, end);
    this.hint = element('p', 'note-edit-hint');
    this.hint.setAttribute('role', 'status');
    this.hint.hidden = true;
    this.buildLink();
    this.buildConflict();
    this.error = element('p', 'error note-edit-error');
    this.error.setAttribute('role', 'alert');
    this.error.hidden = true;
    this.editFrame = element('iframe', 'note-edit-frame');
    this.editFrame.setAttribute('sandbox', SANDBOX);
    this.editFrame.referrerPolicy = 'no-referrer';
    this.node.append(this.bar, this.hint, this.linkForm, this.conflict, this.error, this.editFrame);
  }

  tool({ label, icon: name, text, key, run }) {
    const control = button(text ?? '', 'icon note-tool', () => run(this));
    if (name) control.append(icon(name));
    control.setAttribute('aria-label', label);
    control.title = key ? `${label} (${key})` : label;
    // The pointer leaves the caret and the selection in the note.
    control.addEventListener('mousedown', (event) => event.preventDefault());
    return control;
  }

  buildLink() {
    this.linkForm = element('form', 'note-edit-link');
    this.linkForm.hidden = true;
    const field = element('label', 'field', 'Link address');
    this.linkInput = document.createElement('input');
    this.linkInput.type = 'text';
    this.linkInput.autocomplete = 'off';
    this.linkInput.spellcheck = false;
    this.linkInput.placeholder = 'https://';
    field.append(this.linkInput);
    const apply = element('button', 'small primary', 'Apply');
    apply.type = 'submit';
    this.unlinkButton = button('Remove link', 'small ghost', () => this.unlink());
    this.linkError = element('p', 'error');
    this.linkError.setAttribute('role', 'alert');
    this.linkError.hidden = true;
    const actions = element('div', 'note-edit-link-actions');
    actions.append(apply, this.unlinkButton, button('Cancel', 'small ghost', () => this.closeLink()));
    this.linkForm.append(field, actions, this.linkError);
    this.linkForm.addEventListener('submit', (event) => {
      event.preventDefault();
      this.applyLink();
    });
  }

  buildConflict() {
    this.conflict = element('div', 'note-conflict');
    this.conflict.setAttribute('role', 'alert');
    this.conflict.hidden = true;
    this.conflictText = element('p', 'note-conflict-text');
    const keep = button('Keep mine as the newest', 'small primary', () => this.save(this.newest));
    this.dropButton = button('Drop mine and read it', 'small ghost', () => this.drop());
    const actions = element('div', 'note-conflict-actions');
    actions.append(keep, this.dropButton);
    this.conflict.append(this.conflictText, actions);
  }

  buildDiscard() {
    this.discard = element('dialog', 'dialog');
    const form = element('form', '');
    form.method = 'dialog';
    const title = element('h2', '', 'Discard your changes?');
    title.id = `discard-note-title-${(editors += 1)}`;
    this.discard.setAttribute('aria-labelledby', title.id);
    const keep = button('Keep editing', 'cancel', () => this.discard.close());
    keep.autofocus = true;
    const sure = element('button', 'danger', 'Discard');
    sure.type = 'submit';
    const actions = element('div', 'actions');
    actions.append(keep, sure);
    form.append(title, element('p', 'lead', 'What you changed in this note is not saved.'), actions);
    this.discard.append(form);
    addCloseButton(this.discard);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.discard.close();
      if (this.note !== null) drafts.delete(this.note.id);
      this.close('cancelled');
    });
    this.discard.addEventListener('close', () => this.note !== null && this.focusNote());
    document.body.append(this.discard);
  }

  // Edit `note` ({ id, title, version, content }), from its draft when one is kept.
  start(note) {
    if (active !== null && active !== this) active.leave();
    if (this.note !== null) this.leave();
    active = this;
    const draft = drafts.get(note.id);
    this.note = note;
    this.edit = {};
    this.saving = null;
    this.busy(false);
    this.base = draft?.base ?? note.version;
    this.whole = isWhole(note.content);
    this.restored = draft !== undefined;
    this.from = draft ?? null;
    this.baseline = null;
    this.newest = null;
    this.bar.setAttribute('aria-label', `Edit ${note.title}`);
    this.editFrame.title = `Editing ${note.title}`;
    this.hint.textContent = this.restored ? 'Your unsaved changes are back.' : '';
    this.hint.hidden = !this.restored;
    for (const part of [this.linkForm, this.conflict, this.error]) part.hidden = true;
    this.editFrame.onload = () => this.loaded();
    this.editFrame.srcdoc = editingDocument(draft?.content ?? note.content, appearance());
    this.frame.after(this.node);
    this.room.classList.add('note-editing');
  }

  doc() {
    return this.note === null ? null : this.editFrame.contentDocument;
  }

  loaded() {
    const doc = this.doc();
    if (!doc?.body) return;
    this.baseline = editedContent(doc, this.whole);
    doc.addEventListener('keydown', (event) => this.key(event));
    doc.addEventListener('paste', (event) => this.plain(event, event.clipboardData));
    doc.addEventListener('drop', (event) => this.plain(event, event.dataTransfer));
    this.focusNote();
  }

  // Pasted or dropped content comes in as its plain text, so that nothing from elsewhere
  // reaches the note.
  plain(event, data) {
    event.preventDefault();
    const text = data?.getData('text/plain') ?? '';
    if (text) this.doc()?.execCommand('insertText', false, text);
  }

  focusNote() {
    this.editFrame.contentWindow?.focus();
    this.doc()?.body.focus();
  }

  // Whether the note differs from what the edit began with.
  changed() {
    const doc = this.doc();
    if (doc?.body === undefined || this.baseline === null) return this.restored;
    return this.restored || editedContent(doc, this.whole) !== this.baseline;
  }

  act(command, value = null) {
    this.editFrame.contentWindow?.focus();
    this.doc()?.execCommand(command, false, value);
  }

  key(event) {
    if ((event.metaKey || event.ctrlKey) && !event.altKey && event.code === 'KeyS') {
      event.preventDefault();
      this.save();
    } else if (event.code === 'Escape' && !event.defaultPrevented) {
      event.preventDefault();
      if (this.linkForm.hidden) this.cancel();
      else this.closeLink();
    }
  }

  // ← and → move between the toolbar's buttons.
  moveInBar(event) {
    if (event.code !== 'ArrowLeft' && event.code !== 'ArrowRight') return;
    const buttons = [...this.bar.querySelectorAll('button:not(:disabled)')];
    const at = buttons.indexOf(document.activeElement);
    if (at < 0) return;
    event.preventDefault();
    const step = event.code === 'ArrowLeft' ? -1 : 1;
    buttons[(at + step + buttons.length) % buttons.length].focus();
  }

  openLink() {
    const doc = this.doc();
    const selection = doc?.getSelection();
    this.range = selection?.rangeCount ? selection.getRangeAt(0).cloneRange() : null;
    const link = this.range?.startContainer.parentElement?.closest('a[href]') ?? null;
    this.linkInput.value = link?.getAttribute('href') ?? '';
    this.unlinkButton.hidden = link === null;
    this.linkError.hidden = true;
    this.linkForm.hidden = false;
    this.linkInput.focus();
    this.linkInput.select();
  }

  closeLink() {
    this.linkForm.hidden = true;
    this.restoreRange();
  }

  restoreRange() {
    const doc = this.doc();
    this.focusNote();
    if (doc === null || this.range === null) return;
    const selection = doc.getSelection();
    selection.removeAllRanges();
    selection.addRange(this.range);
  }

  applyLink() {
    const address = linkAddress(this.linkInput.value);
    if (address === null) {
      this.linkError.textContent = 'Enter an address that starts with https://, http://, mailto: or #.';
      this.linkError.hidden = false;
      return;
    }
    this.linkForm.hidden = true;
    this.restoreRange();
    if (this.range === null || this.range.collapsed) {
      const link = this.doc().createElement('a');
      link.href = address;
      link.textContent = address;
      this.act('insertHTML', link.outerHTML);
    } else {
      this.act('createLink', address);
    }
  }

  unlink() {
    this.linkForm.hidden = true;
    this.restoreRange();
    this.act('unlink');
  }

  // Save the edit as the person's version, based on `base`. The answer comes back to this
  // edit only: when the person has gone to another note, or opened this one again, the edit
  // they left is their draft, which a save it held is taken out of.
  async save(base = this.base) {
    const doc = this.doc();
    const edit = this.edit;
    if (this.saving === edit || !doc?.body) return;
    if (!this.changed()) {
      this.close('cancelled');
      return;
    }
    const { id } = this.note;
    this.saving = edit;
    this.busy(true);
    try {
      const content = editedContent(doc, this.whole);
      const written = await this.kernel.call('kernel.notes.write', { id, content, base, person: true });
      if (this.edit !== edit) {
        settleDraft(id, base, content, written.version);
      } else if (editedContent(doc, this.whole) === content) {
        drafts.delete(id);
        this.close('saved');
      } else {
        // The person wrote on while it was saved: the editor stays, on the saved version.
        drafts.delete(id);
        Object.assign(this, { base: written.version, baseline: content, restored: false, from: null });
        this.hint.hidden = true;
      }
    } catch (error) {
      if (this.edit === edit) await this.refused(error, edit);
    } finally {
      if (this.saving === edit) {
        this.saving = null;
        this.busy(false);
      }
    }
  }

  async refused(error, edit) {
    if (movedTo(error) === null) {
      this.showError(Array.isArray(error.data) ? error.data.map(({ msg }) => msg).join(' ') : error.reason ?? errorText(error));
      return;
    }
    const { id } = this.note;
    let note;
    try {
      note = await this.kernel.call('kernel.notes.get', { id });
    } catch (failure) {
      if (this.edit === edit) this.showError(errorText(failure));
      return;
    }
    if (this.edit !== edit) return;
    this.base = this.newest = note.version;
    this.conflictText.textContent = conflictText(note, writerName(note, this.nameOf));
    this.dropButton.textContent = `Drop mine and read version ${note.version}`;
    this.conflict.hidden = false;
  }

  busy(on) {
    this.saveButton.disabled = on;
    for (const control of this.conflict.querySelectorAll('button')) control.disabled = on;
    if (on) {
      this.error.hidden = true;
      this.conflict.hidden = true;
    }
  }

  showError(text) {
    this.error.textContent = `The note was not saved: ${text}`;
    this.error.hidden = false;
  }

  drop() {
    if (this.note !== null) drafts.delete(this.note.id);
    this.close('dropped');
  }

  cancel() {
    if (this.note === null || this.discard.open) return;
    if (this.changed()) this.discard.showModal();
    else this.close('cancelled');
  }

  // Close the editor where the person went elsewhere, keeping what changed as a draft.
  leave() {
    const doc = this.doc();
    if (this.note === null) return;
    if (doc?.body && this.changed()) {
      drafts.set(this.note.id, { content: editedContent(doc, this.whole), base: this.base });
    }
    this.close('left');
  }

  close(outcome) {
    if (this.note === null) return;
    this.note = null;
    this.edit = null;
    this.range = null;
    if (this.discard.open) this.discard.close();
    this.editFrame.onload = null;
    this.editFrame.srcdoc = '';
    this.node.remove();
    this.room.classList.remove('note-editing');
    if (active === this) active = null;
    this.ended(outcome);
  }

  restyle() {
    const style = this.doc()?.getElementById('qoqpit-edit-style');
    if (!style) return;
    const { theme, tokens } = appearance();
    style.textContent = editStyle(theme, tokens);
  }
}

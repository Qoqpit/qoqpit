// The file open in the Files panel (files.js): text with its line numbers and its
// language's colours (vendor/highlight, loaded the first time a file needs it), Markdown
// formatted as the chat formats an answer (markdown.js) or as its raw text, an image as a
// picture from a `data:` address, a PDF in the browser's own viewer from a `blob:` address,
// and for a file too large or not text, its kind and size, with nothing of it loaded. A file
// that changed since it was read is marked, and Reload reads it again. Its head copies its
// path, and a text file has Edit, which shows it in the editor (file-editor.js) in the same
// place; a file opened again with an edit left open shows that edit.

import { copyText } from './chat-selection.js';
import { coloured, highlighter } from './code-colours.js';
import { canEdit, draftKey, encodeText, fileDrafts } from './file-edit-model.js';
import { FileEditor } from './file-editor.js';
import { icon } from './icons.js';
import {
  COLOUR_LIMIT,
  decodeBytes,
  decodeText,
  isMarkdown,
  kindLabel,
  languageOf,
  lineCount,
  nameOf,
  noticeOf,
  parentOf,
  sizeText,
} from './files-model.js';
import { markdown } from './markdown.js';

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(name, label, action) {
  const control = element('button', 'tb icon-tb');
  control.type = 'button';
  control.title = label;
  control.setAttribute('aria-label', label);
  control.append(icon(name));
  control.addEventListener('click', () => action(control));
  return control;
}

export class FileView {
  // `reload()` reads the file again; `chooseRaw(raw)` shows Markdown as its raw text or not;
  // `session()` and `folder()` are the session's id and folder, for its edits and paths.
  constructor({ root, reload, chooseRaw, kernel, session, folder }) {
    Object.assign(this, { root, reload, chooseRaw, session, folder });
    this.address = null;
    this.shown = null;
    this.options = { raw: false, changed: false };
    this.drawing = 0;
    this.editor = new FileEditor({ kernel, ended: (outcome, saved) => this.edited(outcome, saved) });
  }

  // Nothing open: a quiet line saying what to do.
  empty() {
    this.clear();
    this.root.append(element('p', 'files-empty files-idle', 'Choose a file to read it here.'));
  }

  loading(path) {
    if (this.shown?.path === path) return;
    this.clear();
    this.root.append(this.head(path, null, false), element('p', 'files-empty', 'Reading…'));
  }

  failed(path, text) {
    this.clear();
    this.root.append(this.head(path, null, false), element('p', 'files-error', text));
  }

  // Show `content`, as `kernel.sessions.files.read` gives it; `raw` shows Markdown as text,
  // `changed` marks it as changed since it was read. A file shown again keeps its scroll.
  show(content, { raw, changed }) {
    const again = this.shown?.path === content.path;
    this.options = { raw, changed };
    if (again && this.editor.path === content.path) {
      this.shown = content;
      this.markEdit();
      return;
    }
    const scroll = again ? this.root.querySelector('.file-scroll') : null;
    const at = scroll === null ? null : { top: scroll.scrollTop, left: scroll.scrollLeft };
    this.clear();
    this.shown = content;
    this.root.append(this.head(content.path, content, changed, raw), this.body(content, raw));
    const next = this.root.querySelector('.file-scroll');
    if (at !== null && next !== null) Object.assign(next, { scrollTop: at.top, scrollLeft: at.left });
    if (!again && fileDrafts.has(draftKey(this.session(), content.path))) this.startEdit();
  }

  // Edit: the file shown, in the editor in its place.
  startEdit() {
    if (this.shown === null || !this.editor.start(this.session(), this.shown)) return;
    this.drawing += 1;
    this.root.replaceChildren(this.editor.node);
    this.markEdit();
    this.editor.focus();
  }

  // The editor's mark: the file changed on disk since it was read, or since the edit began.
  markEdit() {
    this.editor.mark(this.options.changed || this.shown.modified !== this.editor.base);
  }

  // The editor closed: the file as saved, read again; as it was; or the newer one on disk.
  edited(outcome, saved) {
    if (outcome === 'left' || this.shown === null) return;
    if (outcome === 'saved') {
      const { written, text } = saved;
      this.shown = { ...this.shown, size: written.size, modified: written.modified, data: encodeText(text) };
      this.options.changed = false;
    }
    this.show(this.shown, this.options);
    if (outcome === 'saved' || outcome === 'dropped') this.reload();
    this.root.querySelector('.file-edit-open')?.focus({ preventScroll: true });
  }

  // Mark the file shown as changed since it was read, or not, without drawing it again.
  mark(changed) {
    this.options.changed = changed;
    if (this.editor.open) {
      this.markEdit();
      return;
    }
    const head = this.root.querySelector('.file-head');
    if (head === null || this.shown === null) return;
    head.querySelector('.file-changed')?.remove();
    if (changed) head.querySelector('.file-title').after(this.changedMark());
  }

  clear() {
    this.editor.leave();
    this.drawing += 1;
    if (this.address !== null) URL.revokeObjectURL(this.address);
    this.address = null;
    this.shown = null;
    this.root.replaceChildren();
  }

  head(path, content, changed, raw = false) {
    const head = element('div', 'file-head');
    const title = element('div', 'file-title');
    title.title = path;
    title.append(element('span', 'file-name', nameOf(path)));
    const folder = parentOf(path);
    if (folder) title.append(element('span', 'file-folder', folder));
    head.append(title);
    if (changed) head.append(this.changedMark());
    if (content === null) return head;
    head.append(element('span', 'file-about', `${kindLabel(content)} · ${sizeText(content.size)}`));
    if (isMarkdown(content.path) && content.data !== null && !content.large) head.append(this.rawSwitch(raw));
    if (canEdit(content)) head.append(this.editButton(content));
    head.append(iconButton('copy', 'Copy path', (control) => this.copyPath(control, content.path)));
    return head;
  }

  editButton(content) {
    const edit = element('button', 'tb file-edit-open');
    edit.type = 'button';
    edit.append(icon('pen'), 'Edit');
    edit.title = 'Edit the file';
    if (fileDrafts.has(draftKey(this.session(), content.path))) {
      edit.classList.add('unsaved');
      edit.title = 'Edit the file: your unsaved changes are kept';
    }
    edit.addEventListener('click', () => this.startEdit());
    return edit;
  }

  // Copy path: the file's whole path on the session's computer, said in the button's tooltip.
  async copyPath(control, path) {
    const folder = (this.folder() ?? '').replace(/\/+$/, '');
    const copied = await copyText(folder ? `${folder}/${path}` : path);
    const said = copied ? 'Copied' : 'The browser did not let the page copy';
    control.title = said;
    control.setAttribute('aria-label', said);
    control.replaceChildren(icon(copied ? 'check' : 'copy'));
    setTimeout(() => {
      control.title = 'Copy path';
      control.setAttribute('aria-label', 'Copy path');
      control.replaceChildren(icon('copy'));
    }, 1500);
  }

  changedMark() {
    const mark = element('div', 'file-changed');
    mark.setAttribute('role', 'status');
    mark.append(element('span', 'file-changed-text', 'Changed'));
    const again = element('button', 'small ghost file-reload');
    again.type = 'button';
    again.title = 'Read the file again';
    again.append(icon('refresh'), element('span', '', 'Reload'));
    again.addEventListener('click', () => this.reload());
    mark.append(again);
    return mark;
  }

  rawSwitch(raw) {
    const group = element('div', 'segmented file-raw');
    group.setAttribute('role', 'radiogroup');
    group.setAttribute('aria-label', 'Show Markdown');
    for (const [label, value] of [['Formatted', false], ['Raw', true]]) {
      const choice = element('button', '', label);
      choice.type = 'button';
      choice.setAttribute('role', 'radio');
      choice.setAttribute('aria-checked', String(raw === value));
      choice.addEventListener('click', () => this.chooseRaw(value));
      group.append(choice);
    }
    return group;
  }

  body(content, raw) {
    const notice = noticeOf(content);
    if (notice !== null) {
      const box = element('div', 'file-notice');
      box.append(icon('notes'), element('p', 'file-notice-title', notice.title), element('p', 'file-notice-about', notice.about));
      return box;
    }
    if (content.kind === 'image') return this.picture(content);
    if (content.kind === 'pdf') return this.document(content);
    const text = decodeText(content.data);
    if (isMarkdown(content.path) && !raw) {
      const page = element('div', 'file-scroll file-markdown');
      const words = element('div', 'markdown');
      words.append(markdown(text));
      page.append(words);
      return page;
    }
    return this.code(text, content.path);
  }

  picture(content) {
    const room = element('div', 'file-scroll file-picture');
    const picture = element('img');
    picture.alt = nameOf(content.path);
    picture.src = `data:${content.mime};base64,${content.data}`;
    room.append(picture);
    return room;
  }

  document(content) {
    this.address = URL.createObjectURL(new Blob([decodeBytes(content.data)], { type: 'application/pdf' }));
    const frame = element('iframe', 'file-pdf');
    frame.title = nameOf(content.path);
    frame.src = this.address;
    return frame;
  }

  // The text with its line numbers beside it, coloured once its grammar is loaded.
  code(text, path) {
    const room = element('div', 'file-scroll file-code');
    const numbers = Array.from({ length: lineCount(text) }, (_, index) => index + 1).join('\n');
    const lines = element('pre', 'file-lines', numbers);
    lines.setAttribute('aria-hidden', 'true');
    const words = element('pre', 'file-text');
    const code = element('code', 'hljs', text);
    words.append(code);
    room.append(lines, words);
    const language = languageOf(path);
    if (language !== null && text.length <= COLOUR_LIMIT) this.colour(code, text, language);
    return room;
  }

  async colour(code, text, language) {
    const drawing = this.drawing;
    try {
      const hljs = await highlighter(language);
      if (drawing !== this.drawing) return;
      code.replaceChildren(coloured(hljs.highlight(text, { language, ignoreIllegals: true }).value));
      code.dataset.language = language;
    } catch {
      // The text stays plain.
    }
  }
}

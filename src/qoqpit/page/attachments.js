// Files and pictures attached to a message (attachment-draft.js keeps and sends them): Attach
// in the field's row, which opens the browser's file chooser, a file pasted into the field or
// dropped on the chat, each sent at once to the session's computer; over the text, each one
// a 44 px chip, a thumbnail of a picture or a file's mark, its name, kind and size, and a
// remove button reached with Tab, the limit beside them; a file refused, over the limit or not
// kept, a warning frame saying why with Choose another, the rest of the draft untouched. A
// message the person sent shows the files it carried as quiet chips under it; its pictures
// show through chat-images.js. The strip has its height from its first drawing.

import {
  AttachmentDraft,
  DEFAULT_LIMITS,
  LIMITS,
  fileLine,
  isPicture,
  limitLine,
  refusal,
  upload,
} from './attachment-draft.js';
import { element } from './chat-elements.js';
import { icon } from './icons.js';

const THUMB = 68; // pixels of a kept thumbnail's longer side: a 34 px chip at twice the density
const WAIT = 'Wait until the files are sent';

// The files a person's message carried, but its pictures: quiet chips under it.
export function sentFiles(event) {
  const files = (event.files ?? []).filter((file) => !file.image);
  if (files.length === 0) return [];
  const row = element('div', 'msg-files');
  row.append(...files.map((file) => {
    const chip = element('span', 'msg-file');
    chip.title = file.path;
    chip.append(icon('file'), element('span', 'msg-file-name', file.name), element('span', 'msg-file-line', fileLine(file)));
    return chip;
  }));
  return [row];
}

// A small picture of an image file, as a `data:` address kept with its chip; null for one the
// browser cannot read.
async function thumbnail(file) {
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, THUMB / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    return canvas.toDataURL('image/png');
  } catch {
    return null;
  }
}

// The files a paste or a drop brings, without folders, which the browser gives as files it
// cannot read; `folders` says whether there were any.
export function filesOf(transfer) {
  const items = [...(transfer?.items ?? [])].filter((item) => item.kind === 'file');
  const folder = items.map((item) => item.webkitGetAsEntry?.()?.isDirectory === true);
  const files = items.length > 0 ? items.map((item) => item.getAsFile()) : [...(transfer?.files ?? [])];
  return { files: files.filter((file, at) => file !== null && !folder[at]), folders: folder.includes(true) };
}

export class AttachmentField {
  // `box` is the message field's text, which a paste reaches; `changed()` is told after the
  // strip is drawn again, so that the chat keeps its newest message in sight.
  constructor({ kernel, storage = null, box, changed = () => {} }) {
    this.kernel = kernel;
    this.box = box;
    this.changed = changed;
    this.draft = new AttachmentDraft(storage);
    this.limits = DEFAULT_LIMITS;
    this.sending = new Map(); // session id → files on their way, { key, name, size, thumb, share }
    this.session = null;
    this.enabled = true;
    this.button = element('button', 'icon compose-attach');
    this.button.type = 'button';
    this.button.append(icon('plus'));
    this.button.addEventListener('click', () => this.choose());
    this.chooser = element('input', 'attach-chooser');
    this.chooser.type = 'file';
    this.chooser.multiple = true;
    this.chooser.hidden = true;
    this.chooser.addEventListener('change', () => {
      this.add([...this.chooser.files]);
      this.chooser.value = '';
    });
    this.root = element('div', 'compose-attachments');
    this.alert = element('div', 'attach-alert');
    this.alert.setAttribute('role', 'alert');
    this.chips = element('div', 'attach-chips');
    this.limit = element('span', 'attach-limit');
    this.root.append(this.alert, this.chips, this.chooser);
    this.root.hidden = true;
    this.alert.hidden = true;
    this.labelButton();
    box.addEventListener('paste', (event) => this.pasted(event));
    this.draft.onChange((id) => id === this.session?.id && this.draw());
    kernel.onReady(() => kernel.call(LIMITS, {}).then((limits) => {
      this.limits = limits;
      this.labelButton();
      this.draw();
    }, () => {}));
  }

  labelButton() {
    const label = `Attach a picture or file (${limitLine(this.limits).replace(/^Up/, 'up')})`;
    this.button.title = label;
    this.button.setAttribute('aria-label', label);
    this.limit.textContent = limitLine(this.limits);
  }

  // The session shown, and whether its field takes a message now.
  show(session, enabled) {
    if (session?.id !== this.session?.id) this.alert.hidden = true;
    this.session = session;
    this.enabled = enabled;
    this.button.disabled = !enabled;
    this.draw();
  }

  // The ids of the files of session `id`'s next message, or null while one is on its way.
  ready(id) {
    return (this.sending.get(id)?.length ?? 0) > 0 ? null : this.draft.get(id).map((file) => file.id);
  }

  // The files now in a message on its way: kept to put back if it fails.
  take(id) {
    this.draft.take(id);
  }

  restore(id, ids) {
    this.draft.restore(id, ids);
  }

  busy(id) {
    return this.ready(id) === null;
  }

  choose() {
    if (this.enabled) this.chooser.click();
  }

  // Take what a drop on `target` (the chat) brings, marking it while files are over it.
  dropOn(target) {
    const files = (event) => [...(event.dataTransfer?.types ?? [])].includes('Files');
    target.addEventListener('dragover', (event) => {
      if (!files(event) || !this.enabled) return;
      event.preventDefault();
      target.classList.add('dropping');
    });
    target.addEventListener('dragleave', (event) => {
      if (!target.contains(event.relatedTarget)) target.classList.remove('dropping');
    });
    target.addEventListener('drop', (event) => {
      target.classList.remove('dropping');
      if (!files(event) || !this.enabled) return;
      event.preventDefault();
      this.transfer(event.dataTransfer);
    });
  }

  pasted(event) {
    const { files } = filesOf(event.clipboardData);
    if (files.length === 0 || !this.enabled) return;
    event.preventDefault();
    this.add(files);
  }

  transfer(data) {
    const { files, folders } = filesOf(data);
    if (folders) this.warn('A folder cannot be attached; attach the files in it, or a zip of it.');
    this.add(files);
  }

  // Send each file in turn to the session shown, so that their order holds; one refused
  // leaves the others.
  async add(files) {
    const session = this.session;
    if (session === null || files.length === 0) return;
    this.alert.hidden = true;
    for (const file of files) {
      const reason = refusal(file, this.limits);
      if (reason !== null) this.warn(reason);
      else await this.send(session.id, file);
    }
    if (session.id === this.session?.id) this.box.focus();
  }

  async send(id, file) {
    const picture = isPicture(file);
    const going = { key: crypto.randomUUID(), name: file.name, size: file.size, thumb: picture ? await thumbnail(file) : null, share: 0, picture };
    this.sending.set(id, [...(this.sending.get(id) ?? []), going]);
    this.draw();
    try {
      const kept = await upload(this.kernel, id, file, this.limits, (share) => {
        going.share = share;
        if (id === this.session?.id) going.line.textContent = `Sending… ${Math.round(share * 100)}%`;
      });
      if (!going.removed) this.draft.add(id, { ...kept, thumb: going.thumb });
    } catch (error) {
      const reason = error.reason ?? error.message;
      if (id === this.session?.id) this.warn(reason.startsWith(file.name) ? reason : `${file.name} could not be attached: ${reason}`);
    } finally {
      this.sending.set(id, (this.sending.get(id) ?? []).filter((each) => each !== going));
      if (id === this.session?.id) this.draw();
    }
  }

  // Say why a file was not attached, with Choose another and a close button.
  warn(text) {
    const choose = element('button', 'attach-again', 'Choose another');
    choose.type = 'button';
    choose.addEventListener('click', () => this.choose());
    const close = element('button', 'icon attach-close');
    close.type = 'button';
    close.title = 'Dismiss';
    close.setAttribute('aria-label', 'Dismiss');
    close.append(icon('close'));
    close.addEventListener('click', () => {
      this.alert.hidden = true;
      this.draw();
      this.box.focus();
    });
    this.alert.replaceChildren(icon('warning'), element('span', 'attach-alert-text', text), choose, close);
    this.alert.hidden = false;
    this.draw();
  }

  draw() {
    const id = this.session?.id;
    const kept = id === undefined ? [] : this.draft.get(id);
    const going = id === undefined ? [] : this.sending.get(id) ?? [];
    const focused = this.chips.contains(document.activeElement) ? [...this.chips.querySelectorAll('.attach-remove')].indexOf(document.activeElement) : -1;
    this.chips.replaceChildren(...kept.map((file) => this.chip(file, true)), ...going.map((file) => this.chip(file, false)));
    if (kept.length + going.length > 0) this.chips.append(this.limit);
    this.chips.hidden = kept.length + going.length === 0;
    this.root.hidden = this.chips.hidden && this.alert.hidden;
    if (focused >= 0) {
      const removes = [...this.chips.querySelectorAll('.attach-remove')];
      (removes[Math.min(focused, removes.length - 1)] ?? this.box).focus();
    }
    this.changed();
  }

  chip(file, kept) {
    const chip = element('div', 'attach-chip');
    if (kept) chip.dataset.kept = '';
    const thumb = element('span', file.thumb ? 'attach-thumb' : 'attach-thumb attach-mark');
    if (file.thumb) {
      const image = element('img', 'attach-picture');
      image.src = file.thumb;
      image.alt = '';
      thumb.append(image);
    } else {
      thumb.append(icon(file.picture || file.image ? 'image' : 'file'));
    }
    const words = element('span', 'attach-words');
    const line = element('span', 'attach-line', kept ? fileLine(file) : `Sending… ${Math.round(file.share * 100)}%`);
    if (!kept) file.line = line;
    words.append(element('span', 'attach-name', file.name), line);
    chip.title = kept ? file.path : file.name;
    const remove = element('button', 'icon attach-remove');
    remove.type = 'button';
    remove.title = `Remove ${file.name}`;
    remove.setAttribute('aria-label', remove.title);
    remove.append(icon('close'));
    remove.addEventListener('click', () => this.removed(file, kept));
    chip.append(thumb, words, remove);
    return chip;
  }

  // A chip removed: a kept file leaves the message; one on its way is dropped once kept.
  removed(file, kept) {
    const { id } = this.session;
    if (kept) {
      this.draft.remove(id, file.id);
      return;
    }
    file.removed = true;
    this.sending.set(id, (this.sending.get(id) ?? []).filter((each) => each !== file));
    this.draw();
  }

  hasWaiting(id) {
    return this.draft.has(id);
  }

  // Why the message cannot go yet, or null.
  holdBack(id) {
    return this.busy(id) ? WAIT : null;
  }
}

// The files attached to the unsent message: each sent at once to the session's computer in
// parts through `kernel.sessions.attach`, which keeps it in a folder of the session there,
// then waiting over the message field until the message goes, kept per session in this
// browser (`qoqpit.attachments`) so that a reload keeps what was already sent. A message
// names them by their ids (`kernel.sessions.send`'s `files`); one that could not go puts
// them back. Nothing here knows the page.

import { sizeText } from './chat-images.js';

const KEPT = 'qoqpit.attachments';
export const ATTACH = 'kernel.sessions.attach';
export const LIMITS = 'kernel.sessions.attachLimits';
// The kernel's limits until it has told its own.
export const DEFAULT_LIMITS = { size: 25 * 1024 * 1024, part: 4 * 1024 * 1024 };
const SENT_KEPT = 50; // files of sent messages kept to put back when the message fails
const CHUNK = 0x8000;

const KINDS = {
  png: 'PNG', jpg: 'JPEG', jpeg: 'JPEG', gif: 'GIF', webp: 'WebP', svg: 'SVG', pdf: 'PDF',
  md: 'Markdown', txt: 'Text', csv: 'CSV', json: 'JSON', yaml: 'YAML', yml: 'YAML', toml: 'TOML',
  html: 'HTML', css: 'CSS', js: 'JavaScript', ts: 'TypeScript', py: 'Python', sh: 'Shell',
  log: 'Log', zip: 'ZIP', xml: 'XML', sql: 'SQL', diff: 'Diff', patch: 'Diff',
};

// A file's kind as its chip names it: from its name's extension, else its type, else File.
export function kindOf(name, mime = '') {
  const extension = /\.([A-Za-z0-9]{1,12})$/.exec(name)?.[1]?.toLowerCase();
  if (extension !== undefined) return KINDS[extension] ?? extension.toUpperCase();
  const sub = /^[a-z]+\/([a-z0-9.+-]+)$/.exec(mime)?.[1];
  return sub ? sub.replace(/^x-/, '').toUpperCase() : 'File';
}

// The line under a chip's name: its kind and size.
export function fileLine(file) {
  return `${kindOf(file.name, file.mime)} · ${sizeText(file.size)}`;
}

export function isPicture(file) {
  return /^image\/(png|jpeg|gif|webp)$/.test(file.mime ?? file.type ?? '');
}

// Why a file the person chose cannot be attached, before anything is sent, or null.
export function refusal(file, limits) {
  if (file.size === 0) return `${file.name} is empty.`;
  if (file.size > limits.size) return `${file.name} is ${sizeText(file.size)}. Files up to ${sizeText(limits.size)} can be attached.`;
  return null;
}

// The words beside the chips and in the attach button's tooltip.
export function limitLine(limits) {
  return `Up to ${sizeText(limits.size)} a file`;
}

export function toBase64(bytes) {
  let text = '';
  for (let at = 0; at < bytes.length; at += CHUNK) text += String.fromCharCode(...bytes.subarray(at, at + CHUNK));
  return btoa(text);
}

function key() {
  return [...crypto.getRandomValues(new Uint8Array(12))].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

// Send `file` to session `id`'s computer, a part at a time in order, telling `progress` the
// share sent; gives the file as the kernel keeps it, or throws the kernel's refusal.
export async function upload(kernel, id, file, limits, progress = () => {}) {
  const upload = key();
  for (let offset = 0; offset < file.size;) {
    const part = new Uint8Array(await file.slice(offset, offset + limits.part).arrayBuffer());
    const params = { id, upload, name: file.name, mime: file.type ?? '', size: file.size, offset, data: toBase64(part) };
    const answer = await kernel.call(ATTACH, params);
    offset += part.length;
    progress(offset / file.size);
    if (answer.file) return answer.file;
  }
  throw new Error(`${file.name} was not kept`);
}

function valid(file) {
  return file !== null && typeof file === 'object' && typeof file.id === 'string' && typeof file.name === 'string';
}

export class AttachmentDraft {
  constructor(storage = null) {
    this.use(storage);
    this.listeners = new Set();
  }

  // Keep the files in `storage` (api.js's `pageStorage()`); one that refuses keeps them for
  // this drawing only.
  use(storage) {
    this.storage = storage;
    this.memory = null;
  }

  stored() {
    if (this.memory !== null) return this.memory;
    try {
      const all = JSON.parse(this.storage?.getItem(KEPT) ?? '{}');
      return all !== null && typeof all === 'object' && !Array.isArray(all) ? all : {};
    } catch {
      return {};
    }
  }

  write(all, session) {
    try {
      if (this.storage === null) throw new Error('No storage');
      this.storage.setItem(KEPT, JSON.stringify(all));
      this.memory = null;
    } catch {
      this.memory = all;
    }
    for (const listener of this.listeners) listener(session);
  }

  // The files waiting for session `id`'s next message, in the order they were attached.
  get(id) {
    const kept = this.stored()[id]?.draft;
    return Array.isArray(kept) ? kept.filter(valid) : [];
  }

  has(id) {
    return this.get(id).length > 0;
  }

  set(id, draft) {
    const all = this.stored();
    const sent = all[id]?.sent ?? {};
    if (draft.length === 0 && Object.keys(sent).length === 0) delete all[id];
    else all[id] = { draft, sent };
    this.write(all, id);
  }

  add(id, file) {
    this.set(id, [...this.get(id).filter((each) => each.id !== file.id), file]);
  }

  remove(id, file) {
    this.set(id, this.get(id).filter((each) => each.id !== file));
  }

  // The files of the next message, now on its way: no longer waiting, and kept by id to put
  // back if it fails.
  take(id) {
    const draft = this.get(id);
    if (draft.length === 0) return [];
    const all = this.stored();
    const sent = Object.entries({ ...(all[id]?.sent ?? {}), ...Object.fromEntries(draft.map((file) => [file.id, file])) });
    all[id] = { draft: [], sent: Object.fromEntries(sent.slice(-SENT_KEPT)) };
    this.write(all, id);
    return draft;
  }

  // The files of a message that could not go, by their ids, back ahead of those waiting.
  restore(id, ids = []) {
    const sent = this.stored()[id]?.sent ?? {};
    const back = ids.map((file) => sent[file]).filter(valid);
    if (back.length > 0) this.set(id, [...back, ...this.get(id).filter((file) => !ids.includes(file.id))]);
  }

  // Be told the session whose files changed.
  onChange(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

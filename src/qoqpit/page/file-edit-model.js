// The logic of editing a text file in the Files panel (file-editor.js), which knows nothing of
// the page: whether a file read can be edited, its text as the editor holds it and as it is
// written back, with its byte order mark and its line endings kept, the edits left open per
// session and file, and what a save refused because the file changed on disk says.

import { decodeBytes } from './files-model.js';

const BOM = '\uFEFF';

// The edits left open, by `draftKey`: { text, base, form, original }, kept while the page
// is open, so that an edit outlasts a change of file, view or session.
export const fileDrafts = new Map();

export function draftKey(session, path) {
  return `${session}\n${path}`;
}

// The text of `content` (`kernel.sessions.files.read`) as the editor holds it, with how it
// is written back: { text, form: { bom, ending } }; null for a file that cannot be edited:
// not text, too large to show, or not whole UTF-8. Its lines end as the most of them do,
// with a carriage return or without, as a code editor takes them.
export function editableText(content) {
  if (content?.kind !== 'text' || content.large || typeof content.data !== 'string') return null;
  let text;
  try {
    text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(decodeBytes(content.data));
  } catch {
    return null;
  }
  const bom = text.startsWith(BOM);
  if (bom) text = text.slice(1);
  const returns = text.split('\r\n').length - 1;
  const ending = returns > 0 && returns * 2 >= text.split('\n').length - 1 ? '\r\n' : '\n';
  return { text: text.replace(/\r\n?/g, '\n'), form: { bom, ending } };
}

export function canEdit(content) {
  return editableText(content) !== null;
}

// The text written for the editor's `value`, with the file's mark and its line endings.
export function savedText(value, { bom, ending }) {
  const text = ending === '\r\n' ? value.replace(/\r?\n/g, '\r\n') : value;
  return bom ? `${BOM}${text}` : text;
}

// `text` as the base64 content the panel shows, in UTF-8.
export function encodeText(text) {
  const bytes = new TextEncoder().encode(text);
  let raw = '';
  for (let at = 0; at < bytes.length; at += 0x8000) raw += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  return btoa(raw);
}

// The `modified` of a file a save was refused for because it changed on disk since it was
// read, or null for another refusal.
export function changedOnDisk(error) {
  const modified = error?.data?.modified;
  return Number.isFinite(modified) ? modified : null;
}

// What the editor says of a file written on disk at `modified` (nanoseconds since the epoch)
// after the person began to edit it.
export function conflictText(modified) {
  const when = new Date(modified / 1e6).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return `It was written at ${when}, after you started editing. Cancel keeps you editing, so you can copy what you need first.`;
}

// Whether an edit is left unsaved: one kept as a draft, or the open editor's own.
export function unsavedEdits(editorChanged) {
  return editorChanged || fileDrafts.size > 0;
}

// The person's editing of a note, without the page: the document of the editing frame, the
// content taken back from it, the link a toolbar may make, the content of a note started by
// hand, a refusal because the note moved on, and the drafts left open. The frame's document
// is the note in the note style, under the note's own policy, with its body editable and its
// pictures and drawings kept whole; every node the editor adds is marked, and taken out
// again with the editable state before the content is saved. The kernel checks what is
// saved as it checks an agent's write (note_content.py): nothing the read frame forbids is
// kept, whatever reaches the editing frame.

import { FRAME_POLICY, NOTE_STYLE } from './note-document.js';

const MARK = 'data-qoqpit-edit';
const LOCK = 'data-qoqpit-lock';
// Kept whole while editing: the caret does not go inside them.
const LOCKED = 'svg, img, picture, figure, video, audio, meter, progress';
// Never saved from the editor, even before the kernel's check refuses them.
const DROPPED = 'script, iframe, object, embed, foreignObject, link, base, form, input, textarea, button, select';
const WHOLE = /^\s*(<!doctype|<html[\s>])/i;
const LINK = /^(https?:\/\/|mailto:|#)/i;
export const TITLE_LIMIT = 200;
export const EDIT_STYLE = 'body{outline:none;caret-color:var(--accent);min-height:calc(100vh - 72px)}';

// The edits the person left open, by note id: the content and the version it is based on,
// given back when the person edits the note again.
export const drafts = new Map();

// The editing frame's document for `content`, in the note style with the page's `tokens`
// of its `theme`.
export function editingDocument(content, { theme = 'light', tokens = {} } = {}) {
  const doc = new DOMParser().parseFromString(content, 'text/html');
  const policy = doc.createElement('meta');
  policy.httpEquiv = 'Content-Security-Policy';
  policy.content = FRAME_POLICY;
  const style = doc.createElement('style');
  style.id = 'qoqpit-edit-style';
  style.textContent = editStyle(theme, tokens);
  for (const node of [policy, style]) node.setAttribute(MARK, '');
  doc.head.prepend(policy, style);
  for (const node of doc.querySelectorAll(LOCKED)) {
    if (node.parentElement?.closest(LOCKED)) continue;
    node.setAttribute('contenteditable', 'false');
    node.setAttribute(LOCK, '');
  }
  doc.body.setAttribute('contenteditable', 'true');
  doc.body.setAttribute('spellcheck', 'true');
  return `<!doctype html>${doc.documentElement.outerHTML}`;
}

export function editStyle(theme, tokens) {
  const values = Object.entries(tokens).map(([name, value]) => `${name}:${value};`).join('');
  return `:root{${values}--note-scheme:${theme === 'dark' ? 'dark' : 'light'}}${NOTE_STYLE}${EDIT_STYLE}`;
}

// The note's content as the editing frame's `doc` holds it now, without what the editor
// added: a whole document when the note was one (`whole`), else its parts.
export function editedContent(doc, whole) {
  const root = doc.documentElement.cloneNode(true);
  for (const node of root.querySelectorAll(`[${MARK}], ${DROPPED}`)) node.remove();
  for (const node of root.querySelectorAll(`[${LOCK}]`)) node.removeAttribute('contenteditable');
  for (const node of root.querySelectorAll('*')) {
    for (const { name } of [...node.attributes]) {
      if (name === LOCK || name.toLowerCase().startsWith('on')) node.removeAttribute(name);
    }
  }
  const body = root.querySelector('body');
  for (const name of ['contenteditable', 'spellcheck']) body?.removeAttribute(name);
  if (whole) return `<!doctype html>\n${root.outerHTML}`;
  const head = root.querySelector('head')?.innerHTML.trim() ?? '';
  return `${head}${body?.innerHTML ?? ''}`.trim();
}

// Whether `content` is a whole document, which is saved as one.
export function isWhole(content) {
  return WHOLE.test(content);
}

// The address a link is made with, from what the person typed: a site, an address to write
// to or a part of the note; a bare name of a site is taken as https. Null when it is none.
export function linkAddress(typed) {
  const text = typed.trim();
  if (!text) return null;
  if (LINK.test(text)) return text;
  if (/^[\w.-]+\.[a-z]{2,}(\/\S*)?$/i.test(text)) return `https://${text}`;
  return null;
}

// The content of a note the person starts: its title as a heading, for its agent to write.
export function startedContent(title) {
  const heading = document.createElement('h1');
  heading.textContent = title;
  return heading.outerHTML;
}

// The version the note moved on to, when `error` refused a save for that; else null.
export function movedTo(error) {
  const version = Number(error?.data?.version);
  return Number.isInteger(version) && version >= 1 ? version : null;
}

// What the editor says of the version written meanwhile: who wrote it and when.
export function conflictText(note, writer) {
  const when = note.written ? ` at ${new Date(note.written).toLocaleTimeString()}` : '';
  return `This note changed while you edited it: version ${note.version} was written by ${writer}${when}.`;
}

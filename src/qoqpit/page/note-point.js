// An agent shows a note of its session and points at a part of it (note_showing.py), as moves
// of this page (page-moves.js). `note` opens the note beside the chat of its session, moving
// the page back to that session when it follows it; `notePoint` scrolls the part into view in
// the note's frame and frames it, a heading with its whole section; `noteClear` takes the
// frame away. The frame also goes when the agent's answer has ended, on the person's own
// scroll, click or key in the note, when the note is written again and when it is read
// aloud. A part is named by `#id`, by a heading's words, or by a short quote of its text, as
// it stands or, failing that, by its words as a reading finds them (note-follow.js).

import { locate, wordsOf } from './note-follow.js';
import { CHANGE_MARKS } from './note-selection.js';
import { Refusal } from './page-moves.js';

export const POINTED = 'qoqpit-note-point';
const PARTS = 'h1, h2, h3, h4, h5, h6, p, li, dt, dd, tr, th, td, pre, blockquote, figure, figcaption, caption, table, ul, ol, dl, details, summary, section, article, div';
const HEADING = /^H([1-6])$/;
const QUOTES = /^["'„“”‘’«»]+|["'„“”‘’«»]+$/g;
// How much of a quote's words the note must have for its words to be looked for.
const KNOWN = 0.8;
// The person's own ways of moving in the note, each of which takes the frame away.
const AWAY = ['wheel', 'touchstart', 'mousedown', 'keydown'];
// How long the session has to be quiet, its answer neither worked on nor read aloud, before
// the frame goes; how often that is looked at; how long a note may take to show.
const QUIET = 4000;
const TICK = 500;
const DRAWN = 5000;
// The frame's own style: the note's frame has none of the page's, only its tokens.
const STYLE = `#${POINTED}{position:absolute;z-index:1;box-sizing:border-box;margin:0;padding:0;pointer-events:none;`
  + 'border:2px solid var(--note-point);border-radius:8px;background:var(--note-point-surface)}';

const plain = (text) => text.replace(/\s+/g, ' ').trim().toLowerCase();

// The text of `node` as the note shows it to be, without the words a change removed.
function shownText(node) {
  const walker = node.ownerDocument.createTreeWalker(node, NodeFilter.SHOW_TEXT, {
    acceptNode: (text) => (text.parentElement?.closest(CHANGE_MARKS) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  let text = '';
  for (let found = walker.nextNode(); found !== null; found = walker.nextNode()) text += found.data;
  return text;
}

// The quote's words among the note's words, as a reading finds them, and the smallest part
// that holds them; null where the note has too few of them.
function quoted(doc, wanted) {
  const words = wordsOf(doc.body);
  const known = new Set(words.map(({ word }) => word));
  const asked = wanted.match(/[\p{L}\p{N}]+/gu) ?? [];
  if (asked.length === 0 || asked.filter((word) => known.has(word)).length < asked.length * KNOWN) return null;
  const found = locate(words, wanted);
  if (found === null) return null;
  const range = doc.createRange();
  range.setStart(words[found[0]].node, words[found[0]].start);
  range.setEnd(words[found[1]].node, words[found[1]].end);
  const common = range.commonAncestorContainer;
  return (common.nodeType === Node.ELEMENT_NODE ? common : common.parentElement)?.closest(PARTS) ?? null;
}

// The part of the note in `doc` that `part` names: the element of an `#id`, the heading with
// its words, the smallest part whose text holds the quote, or else the one that holds its
// words; null for none.
export function notePart(doc, part) {
  const body = doc.body;
  if (!body) return null;
  if (part.startsWith('#')) {
    const found = doc.getElementById(part.slice(1));
    return found !== null && body.contains(found) ? found : null;
  }
  const wanted = plain(part.replace(QUOTES, ''));
  if (!wanted) return null;
  const parts = [...body.querySelectorAll(PARTS)].filter((node) => !node.closest(CHANGE_MARKS));
  const heading = parts.find((node) => HEADING.test(node.tagName) && plain(shownText(node)) === wanted);
  if (heading !== undefined) return heading;
  let best = null;
  for (const node of parts) {
    const text = shownText(node);
    if (plain(text).includes(wanted) && (best === null || text.length < best.length)) best = { node, length: text.length };
  }
  return best?.node ?? quoted(doc, wanted);
}

// What a part frames: a heading stands for its section, itself and what follows it up to the
// next heading of the same or a higher level.
export function partRun(node) {
  const level = HEADING.exec(node.tagName)?.[1];
  if (!level) return [node];
  const run = [node];
  for (let next = node.nextElementSibling; next !== null; next = next.nextElementSibling) {
    const other = HEADING.exec(next.tagName)?.[1];
    if (other && other <= level) break;
    run.push(next);
  }
  return run;
}

// The box around the parts of `run`, in the coordinates of their document.
export function runBox(run) {
  const view = run[0].ownerDocument.defaultView;
  const boxes = run.map((node) => node.getBoundingClientRect()).filter((box) => box.width || box.height);
  if (boxes.length === 0) return null;
  const top = Math.min(...boxes.map((box) => box.top));
  const left = Math.min(...boxes.map((box) => box.left));
  const bottom = Math.max(...boxes.map((box) => box.bottom));
  const right = Math.max(...boxes.map((box) => box.right));
  return { top: top + view.scrollY, left: left + view.scrollX, width: right - left, height: bottom - top, inView: top };
}

export class NotePoint {
  // `notes` is the notes' view (notes.js), `moves` the page's moves (page-moves.js),
  // `show(id)` moves the page to the session `id`, `sessions.get(id)` is a session as the
  // sidebar knows it and `reader` the page's one Reader (voice-model.js).
  constructor({ notes, moves, show, sessions, reader }) {
    Object.assign(this, { notes, show, sessions, reader });
    this.pointed = null;
    this.loaded = null;
    moves.handle('note', (move) => this.open(move));
    moves.handle('notePoint', (move) => this.point(move));
    moves.handle('noteClear', () => {
      this.clear();
      return 'The note shows no frame now.';
    });
    notes.frame.addEventListener('load', () => this.reloaded());
    reader.onChange(() => this.readsNote() && this.clear());
  }

  readsNote() {
    return Boolean(this.reader.subject?.note) || Boolean(this.reader.key?.startsWith?.('note:'));
  }

  async open({ session, args }) {
    const note = await this.noteOf(args.note);
    if (note === null || !note.holders.includes(session)) throw new Refusal('This session does not hold the note');
    if (this.notes.editor.open) throw new Refusal('The person is editing a note on this page');
    if (this.notes.session?.id !== session) this.show(session);
    if (this.notes.session?.id !== session) throw new Refusal('This page could not show the session');
    this.notes.open(note.id);
    return `Opened “${note.title}” beside the chat.`;
  }

  // The note `id` as the page knows it, waited for while the page reads the notes.
  async noteOf(id) {
    for (let waited = 0; !this.notes.notes.has(id) && waited < DRAWN; waited += 100) await pause(100);
    return this.notes.notes.get(id) ?? null;
  }

  async point({ session, args }) {
    const { notes } = this;
    if (notes.session?.id !== session) throw new Refusal('This page shows another session');
    // Only the note shown is pointed at: a page that shows none moves nothing.
    const open = notes.visible() ? notes.current() : null;
    if (open === null) throw new Refusal('This page shows no note of this session; open one first');
    if (args.note && args.note !== open.id) throw new Refusal(`This page shows another note, “${open.title}”`);
    if (notes.editor.open) throw new Refusal('The person is editing the note');
    if (notes.history.earlier) throw new Refusal('The page shows an earlier version of the note');
    const doc = await this.drawn(open.id);
    if (doc === null) throw new Refusal('The note did not show on this page in time');
    const node = notePart(doc, args.part);
    if (node === null) throw new Refusal(`Nothing in “${open.title}” matches ${args.part.startsWith('#') ? 'that id' : 'that text'}`);
    this.clear();
    this.pointed = { session, note: open.id, version: notes.shown.version, part: args.part, quietSince: 0 };
    this.mark(node, true);
    this.pointed.timer = setInterval(() => this.check(), TICK);
    return `Framed the part in “${open.title}”.`;
  }

  // The frame's document once the note `id` is drawn in it; null when it is not in time.
  async drawn(id) {
    for (let waited = 0; waited < DRAWN; waited += 100) {
      const doc = this.notes.frame.contentDocument;
      const shown = this.notes.shown;
      if (shown?.id === id && this.loaded === shown && doc?.readyState === 'complete' && doc.body?.childElementCount) return doc;
      await pause(100);
    }
    return null;
  }

  // Draw the frame around `node` in the note's frame, scrolled into view when `scroll`.
  mark(node, scroll) {
    const doc = node.ownerDocument;
    const view = doc.defaultView;
    const run = partRun(node);
    if (!doc.getElementById(`${POINTED}-style`)) {
      const style = doc.createElement('style');
      style.id = `${POINTED}-style`;
      style.textContent = STYLE;
      (doc.head ?? doc.documentElement).append(style);
    }
    const frame = doc.createElement('div');
    frame.id = POINTED;
    frame.setAttribute('aria-hidden', 'true');
    doc.documentElement.append(frame);
    const place = () => {
      const box = runBox(run);
      if (box === null) return;
      Object.assign(frame.style, { left: `${box.left - 8}px`, top: `${box.top - 6}px`, width: `${box.width + 16}px`, height: `${box.height + 12}px` });
    };
    place();
    const away = () => this.clear();
    for (const kind of AWAY) doc.addEventListener(kind, away, true);
    view.addEventListener('resize', place);
    this.pointed.drawn = { frame, doc, undo: () => {
      for (const kind of AWAY) doc.removeEventListener(kind, away, true);
      view.removeEventListener('resize', place);
      frame.remove();
    } };
    const box = runBox(run);
    if (!scroll || box === null) return;
    // Why: a part taller than most of the view shows from its top, or where it starts is cut off.
    const height = view.innerHeight;
    const top = box.height > height * 0.8 ? box.top - 16 : box.top + box.height / 2 - height / 2;
    view.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
  }

  // The frame goes once the session's answer has ended: neither worked on nor read aloud for
  // a while.
  check() {
    const { pointed } = this;
    if (pointed === null) return;
    const busy = this.sessions.get(pointed.session)?.state === 'working' || (this.reader.reading && !this.readsNote());
    if (busy) {
      pointed.quietSince = 0;
      return;
    }
    pointed.quietSince ||= Date.now();
    if (Date.now() - pointed.quietSince >= QUIET) this.clear();
  }

  // The note's frame was drawn again: the same version keeps its frame, as after a change of
  // theme; a new version, or another note, takes it away.
  reloaded() {
    this.loaded = this.notes.shown;
    const { pointed } = this;
    if (pointed === null) return;
    pointed.drawn?.undo();
    pointed.drawn = null;
    const { shown } = this.notes;
    const doc = this.notes.frame.contentDocument;
    const node = shown?.id === pointed.note && shown.version === pointed.version && doc ? notePart(doc, pointed.part) : null;
    if (node === null) this.clear();
    else this.mark(node, false);
  }

  clear() {
    if (this.pointed === null) return;
    clearInterval(this.pointed.timer);
    this.pointed.drawn?.undo();
    this.pointed = null;
  }
}

function pause(delay) {
  return new Promise((resolve) => setTimeout(resolve, delay));
}

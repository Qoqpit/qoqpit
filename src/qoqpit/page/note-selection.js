// The actions for text selected in a note, beside the chat (notes.js) and on the note's own
// page (note-page.js): the bar of selection-bar.js, the chat's own, over a selection in the
// note's frame, kept inside the frame and following the note as it scrolls. It works in
// every part the page draws (headings, tables, lists, code, a figure's text), and an action
// is handed the text as the person sees it, without the note's change marks. Comment
// quotes it in the message field of the session the note is shown with, saying it comes
// from the note; a passage of one cell of a table is quoted after the first cell of its
// row, so that it is understood outside the note. No bar is shown while the person edits
// the note. The frame runs no script: the page reaches into it, as for its pictures. The
// functions above `NoteSelection` know nothing of the page.

import { SelectionBar } from './selection-bar.js';
import { clip, seenText } from './selection-text.js';

// The words gone that note-document.js puts back struck out, which are not the note's.
export const CHANGE_MARKS = 'del.q-del, .q-removed';

function inside(node, selector) {
  return (node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement)?.closest(selector) ?? null;
}

function plain(node) {
  const copy = node.cloneNode(true);
  for (const mark of copy.querySelectorAll(CHANGE_MARKS)) mark.remove();
  return copy.textContent.replace(/\s+/g, ' ').trim();
}

// The text `range` selects in the note's `body`, as the person sees it, without the change
// marks: its part drawn apart in the note's own document, out of sight.
export function noteText(range, body) {
  return seenText(range, body, {
    leave: CHANGE_MARKS,
    apart(part) {
      const drawn = body.ownerDocument.createElement('div');
      drawn.setAttribute('aria-hidden', 'true');
      Object.assign(drawn.style, {
        position: 'fixed',
        top: '0',
        left: '-10000px',
        width: `${body.clientWidth}px`,
        opacity: '0',
        pointerEvents: 'none',
      });
      drawn.append(part);
      body.append(drawn);
      return { words: drawn, drawn };
    },
  });
}

// The part of `range` in the note's `body` that holds any of its words, or null.
export function notePassage(range, body) {
  if (range === null || range.collapsed || !range.intersectsNode(body)) return null;
  const part = clip(range, body);
  return noteText(part, body).trim() === '' ? null : { range: part };
}

// What Comment quotes of `text`, selected by `range`: within one cell of a table's row, the
// row's first cell before it ("184 · 3 of 4"); otherwise the text itself.
export function quotedText(range, text) {
  const cell = inside(range.startContainer, 'td');
  if (cell === null || !cell.contains(range.endContainer)) return text;
  const first = cell.parentElement?.cells?.[0];
  const name = first && first !== cell ? plain(first) : '';
  return name ? `${name} · ${text}` : text;
}

export class NoteSelection extends SelectionBar {
  // `frame` is the note's frame; `note()` the note shown in it ({ title }), or null while
  // none is; `session()` the session it is shown with, or null on its own page; `editing()`
  // whether the person edits it; `reveal()` brings that session's message field into sight,
  // as on a telephone, where the note takes the chat's place.
  constructor({ frame, note, session = () => null, editing = () => false, reveal = () => {}, actions, coarse }) {
    super({ holder: frame, actions, coarse });
    this.frame = frame;
    this.note = note;
    this.shownWith = session;
    this.editing = editing;
    this.reveal = reveal;
    // Each drawing of the note is a document of its own, without the selection of the last.
    frame.addEventListener('load', () => {
      this.close();
      const doc = frame.contentDocument;
      if (doc?.body) this.watch(doc, doc.body);
    });
    new ResizeObserver(() => this.place()).observe(frame);
  }

  find(range) {
    if (this.editing() || this.note() === null || this.frame.hidden) return null;
    return notePassage(range, this.zone);
  }

  session() {
    return this.shownWith();
  }

  home() {
    return this.frame;
  }

  // The passage selected now, as an action gets it, or null: its words, the note's title as
  // its source (`from`), and with `quote` what Comment quotes.
  passage() {
    const note = this.note();
    if (this.found === null || note === null) return null;
    const text = noteText(this.found.range, this.zone);
    return {
      text,
      session: this.shownWith()?.id ?? null,
      source: 'note',
      message: null,
      range: this.found.range.cloneRange(),
      from: `the note ${note.title}`,
      quote: quotedText(this.found.range, text),
      reveal: this.reveal,
    };
  }

  // The selection's lines in the page's terms, kept inside the frame, which scrolls the
  // note; null while the frame is not shown.
  geometry() {
    if (!this.frame.isConnected || this.frame.clientHeight === 0) return null;
    const box = this.frame.getBoundingClientRect();
    const x = box.left + this.frame.clientLeft;
    const y = box.top + this.frame.clientTop;
    const rects = [...this.found.range.getClientRects()]
      .map((rect) => new DOMRect(rect.x + x, rect.y + y, rect.width, rect.height));
    return { rects, area: box, bounds: box };
  }
}

// Following the part of a note being read aloud (note-reading.js): the words of the piece the
// page's Reader speaks are found in the note's frame, from where the last piece ended, and
// highlighted there, scrolled into view when they are out of it. Code, pictures and the
// words a change removed are not read, so they are neither searched nor lit; words speech
// says that the note does not have, such as “A code block.”, are passed over.

import { CHANGE_MARKS } from './note-selection.js';

export const FOLLOW = 'qoqpit-note-reading';
const SKIPPED = `pre, svg, math, script, style, template, img, [aria-hidden="true"], ${CHANGE_MARKS}`;
const WORD = /[\p{L}\p{N}]+/gu;
// How far ahead the next word of a piece is looked for, and how many of its words must be
// found for it to count.
const AHEAD = 6;
const FOUND = 0.6;
// The highlight's own style: the frame has none of the page's.
const STYLE = `::highlight(${FOLLOW}) { background-color: var(--reading); border-radius: 2px; }`;

// The words of `root`, in reading order, each with its text node and where it is in it.
export function wordsOf(root) {
  const doc = root.ownerDocument ?? root;
  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => (node.parentElement?.closest(SKIPPED) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const words = [];
  for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
    for (const found of node.data.matchAll(WORD)) {
      words.push({ word: found[0].toLowerCase(), node, start: found.index, end: found.index + found[0].length });
    }
  }
  return words;
}

// Where among `words` the piece `said` is: `[first, last]`, the indices of its first and
// last word found, looked for from `from` on and then from the start; null where too few of
// its words follow each other there. Its words the note does not have are passed over.
export function locate(words, said, from = 0) {
  const present = new Set(words.map(({ word }) => word));
  const wanted = (said.toLowerCase().match(WORD) ?? []).filter((word) => present.has(word));
  if (wanted.length === 0) return null;
  const needed = Math.max(1, Math.ceil(wanted.length * FOUND));
  for (const start of from > 0 ? [from, 0] : [0]) {
    for (let first = start; first < words.length; first += 1) {
      const lead = wanted.indexOf(words[first].word);
      if (lead < 0 || lead > wanted.length - needed) continue;
      let at = first;
      let found = 1;
      for (const word of wanted.slice(lead + 1)) {
        const next = words.slice(at + 1, at + 1 + AHEAD).findIndex((each) => each.word === word);
        if (next < 0) continue;
        at += next + 1;
        found += 1;
      }
      if (found >= needed) return [first, at];
    }
  }
  return null;
}

// The ranges that light `words`, one for each text node they stand in, so that code and the
// other parts not read between them stay unlit.
export function spans(doc, words) {
  const ranges = [];
  for (const [at, { node, start, end }] of words.entries()) {
    if (words[at - 1]?.node === node) {
      ranges.at(-1).setEnd(node, end);
      continue;
    }
    const range = doc.createRange();
    range.setStart(node, start);
    range.setEnd(node, end);
    ranges.push(range);
  }
  return ranges;
}

export class NoteFollow {
  // `frame()` is the note's frame, `reading()` whether the Reader reads its note now.
  constructor({ reader, frame, reading }) {
    Object.assign(this, { reader, frame, reading });
    this.doc = null;
    this.next = 0;
    this.lit = null;
  }

  // Highlight the piece read now, or nothing while the note is not read.
  draw() {
    const doc = this.frame()?.contentDocument ?? null;
    const view = doc?.defaultView;
    const piece = this.reading() ? this.reader.piece : '';
    if (doc !== this.doc || piece === '') this.next = 0;
    this.doc = doc;
    this.lit?.delete(FOLLOW);
    this.lit = null;
    if (piece === '' || doc?.body == null || view?.Highlight === undefined) return;
    const words = wordsOf(doc.body);
    const found = locate(words, piece, this.next);
    if (found === null) return;
    const [first, last] = found;
    this.next = last + 1;
    const ranges = spans(doc, words.slice(first, last + 1));
    if (doc.head !== null && !doc.getElementById(FOLLOW)) {
      const style = doc.createElement('style');
      style.id = FOLLOW;
      style.textContent = STYLE;
      doc.head.append(style);
    }
    view.CSS.highlights.set(FOLLOW, new view.Highlight(...ranges));
    this.lit = view.CSS.highlights;
    const box = ranges[0].getBoundingClientRect();
    if (box.top < 0 || box.bottom > view.innerHeight) view.scrollBy(0, box.top - view.innerHeight / 3);
  }
}

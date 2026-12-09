// Read aloud, the action of the bar for text selected in the chat (chat-selection.js) and
// in a note beside it (note-selection.js): the selected passage alone is read by the
// page's speech (voice-view.js), with the voice and speed of its settings, and with what
// speech leaves out of a whole answer left out here too: a block of code is named and
// skipped and a bare address is "a link". While it is read, the passage stays highlighted
// and a line above the message field offers Stop; Esc or any key stops it, as it stops a
// whole answer, in the note too. Reading another passage or an answer, starting a voice
// conversation and changing the session stop it. The action is offered only while the chat, with that line, is shown,
// and only where the browser can speak: the voice is on and the browser has a voice, which
// may come only after the page started (`voiceschanged`); nothing is spoken to find out.
// When the browser refuses or fails while reading, the line says so instead of Stop.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { CHANGE_MARKS } from './note-selection.js';
import { canSpeak } from './voice-model.js';

export const HIGHLIGHT = 'qoqpit-reading';
const BLOCKS = 'p, li, h1, h2, h3, h4, h5, h6, blockquote, table, tr, div';
const LABELS = `button, time, svg, [aria-hidden="true"], ${CHANGE_MARKS}`;
// A note's frame has none of the page's styles: the highlight's own goes in with it.
const NOTE_HIGHLIGHT = `::highlight(${HIGHLIGHT}) { background-color: var(--reading); }`;
const SAID = 5000;

function escaped(text) {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function fenced(code) {
  return `\n\n\`\`\`\n${code.replace(/`{3,}/g, '')}\n\`\`\`\n\n`;
}

function source(node) {
  if (node.nodeType === Node.TEXT_NODE) return escaped(node.data);
  const element = node.nodeType === Node.ELEMENT_NODE;
  if (!element && node.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) return '';
  if (element && node.matches(LABELS)) return '';
  if (element && node.matches('pre')) return fenced(node.textContent);
  if (element && node.matches('br')) return '\n';
  const inner = [...node.childNodes].map(source).join('');
  return element && node.matches(BLOCKS) ? `\n\n${inner.trim()}\n\n` : inner;
}

// The passage `range` selects as the Markdown speech reads (voice-model.js): its words,
// each block of the message a paragraph, its blocks of code fenced, so that speech names
// and skips them as in a whole answer, and none of the page's own labels.
export function passageSource(range) {
  const start = range.startContainer;
  const inCode = (start.nodeType === Node.ELEMENT_NODE ? start : start.parentElement)?.closest('pre');
  if (inCode && inCode.contains(range.endContainer)) return fenced(range.toString()).trim();
  return source(range.cloneContents()).replace(/\n{3,}/g, '\n\n').trim();
}

// The same for the whole of `node`, as a note is read aloud (note-reading.js).
export function nodeSource(node) {
  return source(node).replace(/\n{3,}/g, '\n\n').trim();
}

export class SelectionReading {
  // `chat` is the chat's view (chat.js) and `voice` the page's speech (voice-view.js).
  constructor({ chat, voice, highlights = globalThis.CSS?.highlights, Highlight = globalThis.Highlight }) {
    this.chat = chat;
    this.voice = voice;
    this.highlights = highlights;
    this.Highlight = Highlight;
    this.key = null;
    this.range = null;
    this.count = 0;
    this.line = element('div', 'selection-reading');
    this.line.setAttribute('role', 'status');
    this.line.hidden = true;
    const stop = element('button', 'small ghost selection-reading-stop');
    stop.type = 'button';
    stop.title = 'Stop reading (Esc)';
    stop.setAttribute('aria-label', 'Stop reading');
    stop.append(icon('stop'), element('span', '', 'Stop'));
    stop.addEventListener('click', () => this.stop());
    this.stopButton = stop;
    this.text = element('span', 'selection-reading-text', 'Reading the selection aloud');
    this.line.append(icon('speak'), this.text, stop);
    this.timer = 0;
    this.saying = null;
    this.lit = null;
    this.heard = new WeakSet();
    chat.compose.before(this.line);
    voice.reader.onChange(() => this.draw());
  }

  // The bar's Read aloud, registered as `read-aloud`.
  action() {
    return {
      label: 'Read aloud',
      icon: 'speak',
      hint: 'Read the selected text aloud',
      available: () => this.speaks() && this.chat.view.getClientRects().length > 0,
      run: ({ range }) => this.read(range),
    };
  }

  // Whether the browser can speak now: speech on and at least one voice of its own.
  speaks() {
    return this.voice.offers().read && canSpeak(this.voice.speaker);
  }

  read(range) {
    const key = `selection-${++this.count}`;
    this.key = null;
    this.clearSaid();
    if (!this.speaks()) {
      this.say('This browser has no voice to read it aloud');
      return;
    }
    const failed = (_done, error) => error && this.say(`The browser could not read it aloud (${error})`);
    this.voice.reader.read(passageSource(range), { key, onEnd: failed });
    this.listen(range.startContainer.ownerDocument);
    this.key = key;
    this.range = range;
    this.draw();
  }

  stop() {
    if (this.reading) this.voice.reader.stop();
  }

  // A key pressed in a note's frame stops the reading, as one pressed on the page does
  // (voice-view.js), which the frame's keys do not reach.
  listen(doc) {
    if (doc === document || this.heard.has(doc)) return;
    this.heard.add(doc);
    doc.addEventListener('keydown', () => this.stop(), true);
  }

  get reading() {
    return this.key !== null && this.voice.reader.key === this.key;
  }

  // Say in the line why nothing is read, for a while.
  say(text) {
    clearTimeout(this.timer);
    this.saying = text;
    this.draw();
    this.timer = setTimeout(() => this.clearSaid(), SAID);
  }

  clearSaid() {
    clearTimeout(this.timer);
    this.saying = null;
    this.draw();
  }

  draw() {
    if (!this.reading) {
      this.key = null;
      this.range = null;
    }
    const said = !this.reading && this.saying;
    this.line.hidden = !this.reading && !said;
    this.line.classList.toggle('refused', Boolean(said));
    this.text.textContent = said || 'Reading the selection aloud';
    this.stopButton.hidden = Boolean(said);
    this.lit?.delete(HIGHLIGHT);
    this.lit = null;
    const { highlights, Highlight } = this.reading ? this.highlighter(this.range) : {};
    if (highlights === undefined || Highlight === undefined) return;
    highlights.set(HIGHLIGHT, new Highlight(this.range));
    this.lit = highlights;
  }

  // The highlights of the document `range` is in: the page's, or a note frame's, which gets
  // the highlight's style.
  highlighter(range) {
    const doc = range.startContainer.ownerDocument;
    if (doc === document) return { highlights: this.highlights, Highlight: this.Highlight };
    const view = doc.defaultView;
    if (doc.head !== null && !doc.getElementById('qoqpit-reading')) {
      const style = doc.createElement('style');
      style.id = 'qoqpit-reading';
      style.textContent = NOTE_HIGHLIGHT;
      doc.head.append(style);
    }
    return { highlights: view?.CSS?.highlights, Highlight: view?.Highlight };
  }
}

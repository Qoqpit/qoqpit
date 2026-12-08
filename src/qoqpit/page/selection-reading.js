// Read aloud, the action of the bar for text selected in the chat (chat-selection.js): the
// selected passage alone is read by the page's speech (voice-view.js), with the voice and
// speed of its settings, and with what speech leaves out of a whole answer left out here
// too: a block of code is named and skipped and a bare address is "a link". While it is
// read, the passage stays highlighted and a line above the message field offers Stop; Esc
// or any key stops it, as it stops a whole answer. Reading another passage or an answer,
// starting a voice conversation and changing the session stop it. The action is offered
// only where the browser can speak and the voice is on.

import { element } from './chat-elements.js';
import { icon } from './icons.js';

export const HIGHLIGHT = 'qoqpit-reading';
const BLOCKS = 'p, li, h1, h2, h3, h4, h5, h6, blockquote, table, tr, div';
const LABELS = 'button, time, svg, [aria-hidden="true"]';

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

export class SelectionReading {
  // `chat` is the chat's view (chat.js) and `voice` the page's speech (voice-view.js).
  constructor({ chat, voice, highlights = globalThis.CSS?.highlights, Highlight = globalThis.Highlight }) {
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
    this.line.append(icon('speak'), element('span', 'selection-reading-text', 'Reading the selection aloud'), stop);
    chat.compose.before(this.line);
    voice.reader.onChange(() => this.draw());
  }

  // The bar's Read aloud.
  action() {
    return {
      id: 'read',
      label: 'Read aloud',
      icon: 'speak',
      hint: 'Read the selected text aloud',
      available: () => this.voice.offers().read,
      run: ({ range }) => this.read(range),
    };
  }

  read(range) {
    const key = `selection-${++this.count}`;
    this.key = null;
    this.voice.reader.read(passageSource(range), { key });
    this.key = key;
    this.range = range;
    this.draw();
  }

  stop() {
    if (this.reading) this.voice.reader.stop();
  }

  get reading() {
    return this.key !== null && this.voice.reader.key === this.key;
  }

  draw() {
    if (!this.reading) {
      this.key = null;
      this.range = null;
    }
    this.line.hidden = !this.reading;
    if (this.highlights === undefined || this.Highlight === undefined) return;
    if (this.reading) this.highlights.set(HIGHLIGHT, new this.Highlight(this.range));
    else this.highlights.delete(HIGHLIGHT);
  }
}

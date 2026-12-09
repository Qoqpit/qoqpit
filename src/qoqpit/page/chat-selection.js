// The actions for text selected in one message of the chat: the bar of selection-bar.js
// over a selection in the conversation, inside the chat; none for a selection in the
// message field, in the terminal or across the page's controls, and none while no session
// is shown. An action is handed the text as the person sees it, code exact, without the
// page's own labels (times, buttons). The page's own Copy is here too. The functions above
// `ChatSelection` know nothing of the page.

import { element } from './chat-elements.js';
import { SelectionBar, sameRange } from './selection-bar.js';
import { blank, clip, rangeOf, seenText } from './selection-text.js';
import { isMac } from './shortcut-keys.js';
import { refusalText } from './terminal-mouse.js';

function before(node) {
  return [node.parentNode, [...node.parentNode.childNodes].indexOf(node)];
}

function after(node) {
  return [node.parentNode, [...node.parentNode.childNodes].indexOf(node) + 1];
}

// The words of one message of the chat (`list`) that `range` selects, or null: the message,
// its words (`body`) and the part of the range inside them. Text of the message's own labels
// may be selected too, but no text outside the message.
export function selectedPassage(range, list) {
  if (range === null || range.collapsed || !list.contains(range.commonAncestorContainer)) return null;
  const bodies = [...list.querySelectorAll('.msg .msg-body')]
    .filter((body) => range.intersectsNode(body) && clip(range, body).toString().trim() !== '');
  if (bodies.length !== 1) return null;
  const [body] = bodies;
  const message = body.closest('.msg');
  const start = range.compareBoundaryPoints(Range.START_TO_START, rangeOf(message)) < 0;
  const end = range.compareBoundaryPoints(Range.END_TO_END, rangeOf(message)) > 0;
  const outside = !blank(range, start ? [range.startContainer, range.startOffset] : null, start ? before(message) : null)
    || !blank(range, end ? after(message) : null, end ? [range.endContainer, range.endOffset] : null);
  return outside ? null : { message, body, range: clip(range, body) };
}

// The text of a passage as the person sees it: its part of the message drawn apart, in the
// message's own styles, and read as the browser shows it. Controls and times inside it are
// left out.
export function passageText({ message, body, range }) {
  return seenText(range, body, {
    apart(part) {
      const drawn = element('div', 'chat-selection-apart');
      drawn.setAttribute('aria-hidden', 'true');
      const shown = element('div', message.className);
      const words = element('div', body.className);
      words.append(part);
      shown.append(words);
      drawn.append(shown);
      document.body.append(drawn);
      return { words, drawn };
    },
  });
}

// The copy a browser has without its clipboard API, as over plain HTTP: a copy event, in
// the person's own click or key, that carries `text` instead of what is selected. True when
// the browser made the copy with it; the selection and the focus stay as they were. The
// clipboard is never read.
export function copyBySelection(text, doc = document) {
  const selection = doc.getSelection();
  const ranges = Array.from({ length: selection?.rangeCount ?? 0 }, (_, i) => selection.getRangeAt(i).cloneRange());
  const focused = doc.activeElement;
  let carried = false;
  const carry = (event) => {
    event.clipboardData.setData('text/plain', text);
    event.preventDefault();
    carried = true;
  };
  doc.addEventListener('copy', carry, true);
  let made = false;
  try {
    made = doc.execCommand('copy') === true;
  } catch {
    made = false;
  } finally {
    doc.removeEventListener('copy', carry, true);
  }
  const now = Array.from({ length: selection?.rangeCount ?? 0 }, (_, i) => selection.getRangeAt(i));
  if (selection && (now.length !== ranges.length || now.some((range, i) => !sameRange(range, ranges[i])))) {
    selection.removeAllRanges();
    for (const range of ranges) selection.addRange(range);
  }
  if (focused && doc.activeElement !== focused) focused.focus?.({ preventScroll: true });
  return made && carried;
}

// `text` into the clipboard: whether the browser took it, or a promise of that. The
// clipboard API is used where the page has it, and its refusal stands; without it, the
// copy event, which must run in the click or key itself, before anything is awaited.
export function copyText(text, { clipboard = navigator.clipboard, doc = document } = {}) {
  if (typeof clipboard?.writeText === 'function') return clipboard.writeText(text).then(() => true, () => false);
  return copyBySelection(text, doc);
}

// Whether the page can copy at all: with the clipboard API, or with the copy event.
export function canCopy({ clipboard = navigator.clipboard, doc = document } = {}) {
  return typeof clipboard?.writeText === 'function' || doc.queryCommandSupported?.('copy') === true;
}

// The page's own Copy, registered as `copy`: the selected text into the clipboard, or why
// the browser refused.
export function copyAction({ clipboard = navigator.clipboard, mac = isMac(), doc = document } = {}) {
  const said = (made) => (made ? { said: 'Copied' } : { said: refusalText(mac), refused: true });
  return {
    label: 'Copy',
    icon: 'copy',
    hint: 'Copy the selected text',
    available: () => canCopy({ clipboard, doc }),
    run({ text }) {
      const made = copyText(text, { clipboard, doc });
      return typeof made === 'boolean' ? said(made) : made.then(said);
    },
  };
}

export class ChatSelection extends SelectionBar {
  // `chat` is the chat's view (chat.js), whose list holds the messages; `actions` is the
  // register of the actions (selection-actions.js), the page's own unless a test gives one.
  constructor({ chat, actions, coarse }) {
    // Between the conversation and the message box, for the order of Tab.
    super({ holder: chat.list, actions, coarse });
    this.chat = chat;
    this.list = chat.list;
    this.watch(document, this.list);
    new ResizeObserver(() => this.place()).observe(this.list);
  }

  find(range) {
    return this.chat.session === null ? null : selectedPassage(range, this.list);
  }

  session() {
    return this.chat.session;
  }

  home() {
    return this.list;
  }

  // The passage selected now, as an action gets it, or null.
  passage() {
    if (this.found === null) return null;
    return {
      text: passageText(this.found),
      session: this.chat.session?.id ?? null,
      source: 'message',
      message: this.found.message.dataset.id ?? null,
      range: this.found.range.cloneRange(),
    };
  }

  // The selection's lines, inside the conversation, kept inside the whole chat; null while
  // the conversation is not shown.
  geometry() {
    if (!this.list.isConnected || this.list.clientHeight === 0) return null;
    return {
      rects: [...this.found.range.getClientRects()],
      area: this.list.getBoundingClientRect(),
      bounds: this.chat.view.getBoundingClientRect(),
    };
  }
}

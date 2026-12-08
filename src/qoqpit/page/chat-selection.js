// The actions for text selected in one message of the chat: a small bar beside the
// selection, made with the mouse, the keyboard or a touch, that stays inside the chat,
// never covers the selected text and follows it when the chat scrolls. It goes when the
// selection is cleared, on Esc, on a click elsewhere and when the session changes; a
// selection in the message field, in the terminal or across the page's controls has none.
// Tab reaches its buttons while the selection stays. An action is handed the text as the
// person sees it, code exact, without the page's own labels (times, buttons). Copy is the
// page's own action; the others are added with `add` as their parts come, each shown only
// while it can work. The functions above `ChatSelection` know nothing of the page.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { isMac } from './shortcut-keys.js';
import { refusalText } from './terminal-mouse.js';

// The place of each action in the bar, by its id; an id not listed goes last.
export const ACTION_ORDER = ['comment', 'sideChat', 'talk', 'read', 'copy'];
const GAP = 8;
const EDGE = 8;
const SETTLE = 150;
const AFTER_POINTER = 30;
const SAID = 1200;

// The actions shown for a selection, in their order: those that can work now.
export function shownActions(actions) {
  const place = (action) => {
    const at = ACTION_ORDER.indexOf(action.id);
    return at < 0 ? ACTION_ORDER.length : at;
  };
  return actions.filter((action) => action.available?.() ?? true).sort((a, b) => place(a) - place(b));
}

// Where the bar of `width` by `height` goes for a selection drawn as `rects`: above its
// first line seen in `area`, the part of the chat that scrolls, or below its last line
// when there is no room above (first below on a touch screen, whose own menu goes above),
// kept inside `bounds`, the whole chat, by EDGE. With no room either side, it goes at the
// foot of the chat, under the conversation. Null while no line of the selection is seen.
export function bubblePlace({ rects, area, bounds, width, height, coarse = false }) {
  const seen = rects
    .filter((rect) => rect.bottom > area.top && rect.top < area.bottom && rect.right > rect.left)
    .sort((a, b) => a.top - b.top);
  if (seen.length === 0) return null;
  const first = seen[0];
  const last = seen.reduce((low, rect) => (rect.bottom > low.bottom ? rect : low));
  const above = { side: 'above', top: first.top - GAP - height, rect: first };
  const below = { side: 'below', top: last.bottom + GAP, rect: last };
  const fits = (spot) => spot.top >= bounds.top + EDGE && spot.top + height <= bounds.bottom - EDGE;
  const order = coarse ? [below, above] : [above, below];
  const spot = order.find(fits) ?? { side: 'foot', top: bounds.bottom - EDGE - height, rect: last };
  const centre = (spot.rect.left + spot.rect.right) / 2 - width / 2;
  const left = Math.max(bounds.left + EDGE, Math.min(centre, bounds.right - EDGE - width));
  return { side: spot.side, left: Math.round(left), top: Math.round(spot.top) };
}

// Text taken from a selection without the blank lines the view's formatting adds before
// it or the space after it; the spaces that start its first line stay. An end inside code
// (`fromCode`, `toCode`) keeps every character there, blank lines and spaces included.
export function tidyPassage(text, { fromCode = false, toCode = false } = {}) {
  const started = fromCode ? text : text.replace(/^(?:[ \t]*\n)+/, '');
  return toCode ? started : started.replace(/\s+$/, '');
}

function rangeOf(node) {
  const range = document.createRange();
  range.selectNodeContents(node);
  return range;
}

// The part of `range` inside `node`.
function clip(range, node) {
  const inside = rangeOf(node);
  if (range.compareBoundaryPoints(Range.START_TO_START, inside) > 0) inside.setStart(range.startContainer, range.startOffset);
  if (range.compareBoundaryPoints(Range.END_TO_END, inside) < 0) inside.setEnd(range.endContainer, range.endOffset);
  return inside;
}

// Whether the part of `range` between two points holds no text.
function blank(range, from, to) {
  if (from === null || to === null) return true;
  const part = document.createRange();
  part.setStart(...from);
  part.setEnd(...to);
  return part.collapsed || part.toString().trim() === '';
}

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

// The blocks of code in `body` that `range` starts and ends in, or null for an end in
// other words; an end next to a block, with no text between, is in it, as the browser may
// put the end of a selection that takes a block's last character just after the block.
function codeEnds(range, body) {
  const blocks = [...body.querySelectorAll('pre')].filter((pre) => range.intersectsNode(pre));
  if (blocks.length === 0) return [null, null];
  const [first, last] = [blocks[0], blocks.at(-1)];
  const from = blank(range, [range.startContainer, range.startOffset], [first, 0]) ? first : null;
  const to = blank(range, [last, last.childNodes.length], [range.endContainer, range.endOffset]) ? last : null;
  return [from, to];
}

function withoutLabels(part) {
  for (const label of part.querySelectorAll('button, time, svg, [aria-hidden="true"]')) label.remove();
  return part;
}

// The text of a passage as the person sees it: its part of the message drawn apart, in the
// message's own styles, and read as the browser shows it, so that code keeps its lines and
// spaces while the rest flows as on the page. Controls and times inside it are left out.
export function passageText({ message, body, range }) {
  const [from, to] = codeEnds(range, body);
  // Within one block of code, the characters selected are the text, as they are.
  if (from !== null && from === to) return withoutLabels(clip(range, from).cloneContents()).textContent;
  let part = range.cloneContents();
  for (let node = range.commonAncestorContainer; node !== body && node !== null; node = node.parentNode) {
    if (node.nodeType !== Node.ELEMENT_NODE) continue;
    const wrap = node.cloneNode(false);
    wrap.append(part);
    part = wrap;
  }
  const drawn = element('div', message.className);
  const words = element('div', body.className);
  words.append(withoutLabels(part));
  drawn.append(words);
  const apart = element('div', 'chat-selection-apart');
  apart.setAttribute('aria-hidden', 'true');
  apart.append(drawn);
  document.body.append(apart);
  try {
    return tidyPassage(words.innerText, { fromCode: from !== null, toCode: to !== null });
  } finally {
    apart.remove();
  }
}

function sameRange(a, b) {
  return a.startContainer === b.startContainer && a.startOffset === b.startOffset
    && a.endContainer === b.endContainer && a.endOffset === b.endOffset;
}

function editable(node) {
  return node instanceof Element && (node.isContentEditable || node.matches('input, textarea, select'));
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

// The page's own Copy: the selected text into the clipboard, or why the browser refused.
export function copyAction({ clipboard = navigator.clipboard, mac = isMac(), doc = document } = {}) {
  const said = (made) => (made ? { said: 'Copied' } : { said: refusalText(mac), refused: true });
  return {
    id: 'copy',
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

export class ChatSelection {
  // `chat` is the chat's view (chat.js), whose list holds the messages; `actions` are the
  // first actions, the page's Copy unless a test gives others. An action is { id, label,
  // icon, hint, available(), run(passage) }: `run` gets { text, session, message, range },
  // and may answer { said, refused } to be said in the bar before it goes.
  constructor({ chat, actions = [copyAction()], coarse = () => matchMedia('(pointer: coarse)').matches }) {
    this.chat = chat;
    this.list = chat.list;
    this.actions = [...actions];
    this.coarse = coarse;
    this.found = null;
    this.dismissed = null;
    this.selecting = false;
    this.saying = false;
    this.returnTo = null;
    this.timer = 0;
    this.build();
    this.listen();
  }

  build() {
    this.bubble = element('div', 'chat-selection');
    this.bubble.setAttribute('role', 'toolbar');
    this.bubble.setAttribute('aria-label', 'Selected text');
    this.bubble.hidden = true;
    this.buttons = element('div', 'chat-selection-actions');
    this.status = element('p', 'chat-selection-status');
    this.status.setAttribute('role', 'status');
    this.status.hidden = true;
    this.bubble.append(this.buttons, this.status);
    // A press on the bar keeps the selection and the focus where they are.
    this.bubble.addEventListener('pointerdown', (event) => event.preventDefault());
    this.bubble.addEventListener('mousedown', (event) => event.preventDefault());
    this.bubble.addEventListener('keydown', (event) => this.moveFocus(event));
    // Between the conversation and the message box, for the order of Tab.
    this.list.after(this.bubble);
  }

  listen() {
    const later = (wait) => {
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.check(), wait);
    };
    document.addEventListener('selectionchange', () => later(SETTLE));
    document.addEventListener('pointerdown', (event) => {
      if (this.bubble.contains(event.target)) return;
      // A press in the conversation may start a new selection, even of the same words.
      this.selecting = this.list.contains(event.target) && event.button === 0;
      this.close({ dismiss: !this.selecting });
      if (this.selecting) this.dismissed = null;
    }, true);
    const released = () => {
      if (!this.selecting) return;
      this.selecting = false;
      later(AFTER_POINTER);
    };
    document.addEventListener('pointerup', released, true);
    document.addEventListener('pointercancel', released, true);
    document.addEventListener('keydown', (event) => this.key(event));
    document.addEventListener('scroll', () => this.place(), { capture: true, passive: true });
    window.addEventListener('resize', () => this.place());
    new ResizeObserver(() => this.place()).observe(this.list);
  }

  // Add an action to the bar, in its place; it shows from the next selection on.
  add(action) {
    this.actions.push(action);
  }

  // Draw the open bar again with the actions that can work now, as when a voice arrives.
  refresh() {
    if (this.found !== null && !this.saying && !this.bubble.hidden) this.draw(shownActions(this.actions));
  }

  // Hide the bar, as when the session changes; a new selection shows it again.
  hide() {
    this.close({ dismiss: true });
  }

  // The passage selected now, as an action gets it, or null.
  passage() {
    if (this.found === null) return null;
    return {
      text: passageText(this.found),
      session: this.chat.session?.id ?? null,
      message: this.found.message.dataset.id ?? null,
      range: this.found.range.cloneRange(),
    };
  }

  check() {
    if (this.selecting) return;
    const selection = document.getSelection();
    const range = selection.rangeCount > 0 ? selection.getRangeAt(0) : null;
    if (range !== null && this.found !== null && sameRange(range, this.found.selected)) return this.place();
    if (range !== null && this.dismissed !== null && sameRange(range, this.dismissed)) return;
    this.dismissed = null;
    const found = this.chat.session === null ? null : selectedPassage(range, this.list);
    const actions = shownActions(this.actions);
    if (found === null || actions.length === 0) return this.close();
    this.found = { ...found, selected: range.cloneRange() };
    this.draw(actions);
  }

  draw(actions) {
    const focused = this.bubble.contains(document.activeElement);
    this.endSaying();
    this.buttons.replaceChildren(...actions.map((action) => {
      const button = element('button', 'chat-selection-action');
      button.type = 'button';
      button.dataset.action = action.id;
      button.title = action.hint ?? action.label;
      button.setAttribute('aria-label', action.label);
      button.tabIndex = -1;
      button.append(icon(action.icon), element('span', 'chat-selection-label', action.label));
      button.addEventListener('click', () => this.run(action));
      return button;
    }));
    if (this.buttons.firstChild) this.buttons.firstChild.tabIndex = 0;
    this.bubble.hidden = false;
    this.place();
    if (focused && !this.bubble.hidden) this.buttons.firstChild?.focus();
  }

  // Put the bar beside the selection, or out of sight while no line of it is seen.
  place() {
    if (this.found === null) return;
    const rects = [...this.found.range.getClientRects()];
    const shown = this.list.isConnected && this.list.clientHeight > 0;
    const bounds = this.chat.view.getBoundingClientRect();
    // Measured at the corner, as wide as its words or the chat let it be.
    Object.assign(this.bubble.style, { left: '0px', top: '0px', maxWidth: `${Math.max(0, bounds.width - 2 * EDGE)}px` });
    this.bubble.hidden = false;
    const spot = shown ? bubblePlace({
      rects,
      area: this.list.getBoundingClientRect(),
      bounds,
      width: this.bubble.offsetWidth,
      height: this.bubble.offsetHeight,
      coarse: this.coarse(),
    }) : null;
    if (spot === null) {
      this.leaveBubble();
      this.bubble.hidden = true;
      return;
    }
    this.bubble.dataset.side = spot.side;
    this.bubble.style.left = `${spot.left}px`;
    this.bubble.style.top = `${spot.top}px`;
  }

  async run(action) {
    const passage = this.passage();
    if (passage === null) return;
    const answer = await action.run(passage);
    if (this.found === null || !sameRange(this.found.range, passage.range)) return;
    if (!answer?.said) {
      this.close({ dismiss: true });
      return;
    }
    this.leaveBubble();
    this.saying = true;
    this.buttons.hidden = true;
    this.status.hidden = false;
    this.status.textContent = answer.said;
    this.status.classList.toggle('refused', Boolean(answer.refused));
    this.place();
    clearTimeout(this.said);
    this.said = setTimeout(() => this.close({ dismiss: true }), answer.refused ? 4 * SAID : SAID);
  }

  endSaying() {
    clearTimeout(this.said);
    this.saying = false;
    this.buttons.hidden = false;
    this.status.hidden = true;
    this.status.textContent = '';
  }

  // Close the bar; with `dismiss`, it stays closed for the selection there is now.
  close({ dismiss = false } = {}) {
    if (dismiss && this.found !== null) this.dismissed = this.found.selected;
    this.leaveBubble();
    this.found = null;
    this.bubble.hidden = true;
    this.endSaying();
  }

  // Focus in the bar goes back where it came from before the bar goes.
  leaveBubble() {
    if (!this.bubble.contains(document.activeElement)) return;
    const back = this.returnTo?.isConnected ? this.returnTo : this.list;
    back.focus({ preventScroll: true });
  }

  // Tab from the selection goes to the bar; Esc closes it, but in a field, whose Esc is its own.
  key(event) {
    if (this.found === null || this.bubble.hidden || event.defaultPrevented) return;
    const plain = !event.shiftKey && !event.altKey && !event.ctrlKey && !event.metaKey;
    if (event.code === 'Escape' && !event.altKey && !event.ctrlKey && !event.metaKey && !editable(event.target)) {
      event.preventDefault();
      this.close({ dismiss: true });
      return;
    }
    const active = document.activeElement;
    const atSelection = active === null || active === document.body || this.list.contains(active);
    if (event.code === 'Tab' && plain && atSelection && !this.saying) {
      event.preventDefault();
      this.returnTo = active;
      this.buttons.querySelector('[tabindex="0"]')?.focus();
    }
  }

  // The arrows, Home and End move between the bar's buttons, one stop for Tab.
  moveFocus(event) {
    const buttons = [...this.buttons.children];
    const at = buttons.indexOf(document.activeElement);
    if (at < 0 || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return;
    const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: buttons.length - 1 }[event.code];
    if (to === undefined) return;
    event.preventDefault();
    const next = buttons[(to + buttons.length) % buttons.length];
    for (const button of buttons) button.tabIndex = button === next ? 0 : -1;
    next.focus();
  }
}

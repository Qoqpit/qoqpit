// The bar of actions for selected text, one for every place the page shows text to select
// in: a message of the chat (chat-selection.js) and a note (note-selection.js). It stands
// beside the selection, made with the mouse, the keyboard or a touch, inside its place,
// never over the selected text, and follows it as the place scrolls; it goes when the
// selection is cleared, on Esc, on a click elsewhere and when another bar opens. Tab
// reaches its buttons while the selection stays. It shows the actions of
// selection-actions.js's register, each in its place and while it can work, and those still
// coming, off. A place says what a selection there is (`find`), what an action is handed
// (`passage`), where its lines are (`geometry`), the session it is shown with (`session`)
// and where the focus goes back to (`home`). `bubblePlace` knows nothing of the page.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { selectionActions } from './selection-actions.js';

const GAP = 8;
const EDGE = 8;
const SETTLE = 150;
const AFTER_POINTER = 30;
const SAID = 1200;

// The bar open now: one at a time on the page, though the chat and a note's frame each
// keep a selection of their own.
let opened = null;

// Where the bar of `width` by `height` goes for a selection drawn as `rects`: above its
// first line seen in `area`, the part of the place that scrolls, or below its last line
// when there is no room above (first below on a touch screen, whose own menu goes above),
// kept inside `bounds`, the whole place, by EDGE. With no room either side, it goes at the
// foot of the place, under the text. Null while no line of the selection is seen.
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

export function sameRange(a, b) {
  return a.startContainer === b.startContainer && a.startOffset === b.startOffset
    && a.endContainer === b.endContainer && a.endOffset === b.endOffset;
}

function editable(node) {
  return node instanceof Element && (node.isContentEditable || node.matches('input, textarea, select'));
}

export class SelectionBar {
  // The bar goes after `holder`, for the order of Tab; `actions` is the register of the
  // actions (selection-actions.js), the page's own unless a test gives one.
  constructor({ holder, actions = selectionActions, coarse = () => matchMedia('(pointer: coarse)').matches }) {
    this.actions = actions;
    this.coarse = coarse;
    this.doc = null;
    this.zone = null;
    this.found = null;
    this.dismissed = null;
    this.selecting = false;
    this.saying = false;
    this.returnTo = null;
    this.timer = 0;
    this.build(holder);
    this.listen(document);
    window.addEventListener('resize', () => this.place());
    actions.onChange(() => this.refresh());
  }

  build(holder) {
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
    holder.after(this.bubble);
  }

  // A press, a key and a scroll in `doc`, the page's or a note frame's document.
  listen(doc) {
    doc.addEventListener('pointerdown', (event) => this.pressed(event), true);
    doc.addEventListener('keydown', (event) => this.key(event));
    doc.addEventListener('scroll', () => this.place(), { capture: true, passive: true });
  }

  // Watch the selections made in `zone`, the part of `doc` that holds the text; a note's
  // frame is watched again each time it is drawn.
  watch(doc, zone) {
    this.doc = doc;
    this.zone = zone;
    if (doc !== document) this.listen(doc);
    doc.addEventListener('selectionchange', () => this.later(SETTLE));
    const released = () => {
      if (!this.selecting) return;
      this.selecting = false;
      this.later(AFTER_POINTER);
    };
    doc.addEventListener('pointerup', released, true);
    doc.addEventListener('pointercancel', released, true);
  }

  later(wait) {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.check(), wait);
  }

  pressed(event) {
    if (this.bubble.contains(event.target)) return;
    // A press in a note's frame, which the page's document does not hear, closes the bar
    // open in the chat too.
    if (opened !== null && opened !== this && event.target.ownerDocument !== document) opened.close({ dismiss: true });
    // A press in the text may start a new selection, even of the same words.
    this.selecting = Boolean(this.zone?.contains(event.target)) && event.button === 0;
    this.close({ dismiss: !this.selecting });
    if (this.selecting) this.dismissed = null;
  }

  // The actions shown for the selection there is now.
  shown() {
    return this.actions.shown(this.passage(), this.session());
  }

  // Draw the open bar again with the actions that can work now, as when a voice arrives.
  refresh() {
    if (this.found !== null && !this.saying && !this.bubble.hidden) this.draw(this.shown());
  }

  // Hide the bar, as when the session changes; a new selection shows it again.
  hide() {
    this.close({ dismiss: true });
  }

  check() {
    if (this.selecting || this.doc === null) return;
    const selection = this.doc.getSelection();
    const range = selection?.rangeCount > 0 ? selection.getRangeAt(0) : null;
    if (range !== null && this.found !== null && sameRange(range, this.found.selected)) return this.place();
    if (range !== null && this.dismissed !== null && sameRange(range, this.dismissed)) return;
    this.dismissed = null;
    const found = range === null ? null : this.find(range);
    if (found === null) return this.close();
    this.found = { ...found, selected: range.cloneRange() };
    const actions = this.shown();
    if (actions.length === 0) return this.close();
    this.draw(actions);
  }

  draw(actions) {
    if (opened !== null && opened !== this) opened.close({ dismiss: true });
    opened = this;
    const focused = this.bubble.contains(document.activeElement);
    this.endSaying();
    this.buttons.replaceChildren(...actions.map((action) => {
      const button = element('button', 'chat-selection-action');
      button.type = 'button';
      button.dataset.action = action.id;
      button.title = action.hint;
      button.setAttribute('aria-label', action.label);
      // An action still coming stays in the bar's order and in reach of Tab, but does nothing.
      if (action.coming) button.setAttribute('aria-disabled', 'true');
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
    const where = this.geometry();
    if (where !== null) {
      // Measured at the corner, as wide as its words or the place let it be.
      const width = Math.max(0, where.bounds.width - 2 * EDGE);
      Object.assign(this.bubble.style, { left: '0px', top: '0px', maxWidth: `${width}px` });
    }
    this.bubble.hidden = false;
    const spot = where === null ? null : bubblePlace({
      ...where,
      width: this.bubble.offsetWidth,
      height: this.bubble.offsetHeight,
      coarse: this.coarse(),
    });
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
    if (passage === null || action.coming) return;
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
    if (opened === this) opened = null;
  }

  // Focus in the bar goes back where it came from before the bar goes.
  leaveBubble() {
    if (!this.bubble.contains(document.activeElement)) return;
    const back = this.returnTo?.isConnected ? this.returnTo : this.home();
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
    const doc = event.target.ownerDocument ?? event.target;
    const active = doc.activeElement;
    const atSelection = active === null || active === doc.body || Boolean(this.zone?.contains(active));
    if (event.code === 'Tab' && plain && atSelection && !this.saying) {
      event.preventDefault();
      // From a note's frame, the focus comes back to the frame.
      this.returnTo = doc === document ? active : null;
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

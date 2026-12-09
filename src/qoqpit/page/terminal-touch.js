// A finger in the terminal view. A swipe up or down scrolls the terminal's history at the
// speed of the finger and goes on for a moment after a quick one, as a page does; where the
// program takes the mouse or shows a screen of its own, it scrolls as the mouse's wheel does
// there, by the program's own reports or arrows. A tap gives the terminal the keyboard. A long
// press selects the line under the finger, moving on selects more lines, and the selection
// offers Copy and Select all above it. Paste is offered from the row of keys (terminal-keys.js).
// The functions above `TerminalTouch` know nothing of the page.

import { copyText } from './chat-selection.js';
import { within } from './terminal-mouse.js';

const SLOP = 8;
const PRESS = 500;
const SAMPLED = 100;
const FLING = 0.3;
const FASTEST = 8;
const STOP = 0.02;
const FRICTION = 325;
const EDGE = 8;
export const COPY_REFUSED = 'The browser did not let the page copy.';
export const PASTE_REFUSED = 'The browser did not let the page paste. Allow it to read the clipboard.';

// The whole lines a finger moved by, at `cell` pixels a line, with what is left of a line
// for the next move: { lines, rest }, positive when the finger went down.
export function linesMoved(rest, delta, cell) {
  const moved = rest + delta;
  const lines = Math.trunc(moved / cell);
  return { lines, rest: moved - lines * cell };
}

// How fast the finger went at its end, in pixels a millisecond, from its last positions
// ({ y, at }) within a tenth of a second; 0 for a finger that stopped before it let go.
export function speedOf(samples, now) {
  const recent = samples.filter((sample) => now - sample.at <= SAMPLED);
  if (recent.length < 2) return 0;
  const [first, last] = [recent[0], recent.at(-1)];
  return last.at > first.at ? (last.y - first.y) / (last.at - first.at) : 0;
}

// A fling after `elapsed` milliseconds more: the distance it went and its speed now, slowing
// as a page does; null once it is too slow to go on.
export function flung(speed, elapsed) {
  const next = speed * Math.exp(-elapsed / FRICTION);
  if (Math.abs(next) < STOP) return null;
  return { distance: speed * elapsed, speed: next };
}

// Paste the clipboard into `term` as typed, in the form the program asked for; `say(text, at)`
// tells why not, by the button `from`.
export async function pasteClipboard(term, from, say, clipboard = navigator.clipboard) {
  let text;
  try {
    text = await clipboard.readText();
  } catch {
    const box = from.getBoundingClientRect();
    say(PASTE_REFUSED, { x: box.left + box.width / 2, y: box.top });
    return;
  }
  if (term !== null && text !== '') term.paste(text);
}

export class TerminalTouch {
  // `term` is the view's xterm.js terminal drawn in `screen`; `say(text, at, refused)` shows
  // a short word by a place on the page (terminal-mouse.js).
  constructor({ term, screen, say }) {
    this.term = term;
    this.screen = screen;
    this.say = say;
    this.touch = null;
    this.menu = null;
    this.frame = 0;
    this.touched = 0;
    const on = (target, type, handler, options) => {
      target.addEventListener(type, handler, options);
      return () => target.removeEventListener(type, handler, options);
    };
    this.unbind = [
      on(screen, 'touchstart', (event) => this.start(event), { passive: true }),
      on(screen, 'touchmove', (event) => this.move(event), { passive: false }),
      on(screen, 'touchend', (event) => this.end(event)),
      on(screen, 'touchcancel', () => this.cancel()),
      on(screen, 'contextmenu', (event) => this.recent() && event.preventDefault()),
      on(document, 'touchstart', (event) => !this.menu?.contains(event.target) && this.hide(), { capture: true, passive: true }),
    ];
    this.selected = term.onSelectionChange(() => !term.hasSelection() && this.hide());
  }

  start(event) {
    this.stopFling();
    this.touched = performance.now();
    if (event.touches.length !== 1) {
      this.cancel();
      return;
    }
    const { clientX: x, clientY: y } = event.touches[0];
    this.touch = { x0: x, y0: y, x, y, rest: 0, moved: false, selecting: null, samples: [{ y, at: event.timeStamp }] };
    this.touch.press = setTimeout(() => this.press(), PRESS);
  }

  move(event) {
    const touch = this.touch;
    if (touch === null || event.touches.length !== 1) return;
    const { clientX: x, clientY: y } = event.touches[0];
    if (!touch.moved && Math.hypot(x - touch.x0, y - touch.y0) < SLOP) return;
    event.preventDefault();
    clearTimeout(touch.press);
    touch.moved = true;
    if (touch.selecting !== null) {
      const line = this.lineAt(y);
      this.term.selectLines(Math.min(touch.selecting, line), Math.max(touch.selecting, line));
    } else {
      this.scroll(y - touch.y, x, y);
    }
    Object.assign(touch, { x, y });
    touch.samples = [...touch.samples, { y, at: event.timeStamp }].filter((sample) => event.timeStamp - sample.at <= SAMPLED);
  }

  end(event) {
    const touch = this.touch;
    if (touch === null) return;
    this.touch = null;
    clearTimeout(touch.press);
    this.touched = performance.now();
    if (touch.selecting !== null) {
      event.preventDefault();
      this.show({ x: touch.x, y: touch.y });
    } else if (!touch.moved) {
      this.term.focus();
    } else {
      this.fling(speedOf(touch.samples, event.timeStamp), touch);
    }
  }

  // A touch the browser took over, or a second finger: a selection made stays and is offered.
  cancel() {
    const touch = this.touch;
    this.touch = null;
    if (touch === null) return;
    clearTimeout(touch.press);
    if (touch.selecting !== null) this.show({ x: touch.x, y: touch.y });
  }

  // A long press: the line under the finger is selected.
  press() {
    const touch = this.touch;
    if (touch === null || touch.moved) return;
    touch.selecting = this.lineAt(touch.y);
    this.term.selectLines(touch.selecting, touch.selecting);
  }

  recent() {
    return this.touch !== null || performance.now() - this.touched < 1000;
  }

  // The height of a line on the screen, and the line of the buffer at the height `y`.
  cell() {
    const screen = this.term.element?.querySelector('.xterm-screen');
    const height = screen?.getBoundingClientRect().height ?? 0;
    return height > 0 ? height / this.term.rows : 16;
  }

  lineAt(y) {
    const box = this.term.element.querySelector('.xterm-screen').getBoundingClientRect();
    const row = within(Math.floor((y - box.top) / this.cell()), 0, this.term.rows - 1);
    return this.term.buffer.active.viewportY + row;
  }

  // Scroll by a finger's move of `delta` pixels, down to see what came before. The history
  // moves with the finger; where the program takes the mouse or shows its own screen, each
  // line is a turn of the wheel there, at the finger.
  scroll(delta, x, y) {
    const touch = this.touch ?? this.flingAt;
    const { lines, rest } = linesMoved(touch.rest, delta, this.cell());
    touch.rest = rest;
    if (lines === 0) return;
    const term = this.term;
    if (term.modes.mouseTrackingMode === 'none' && term.buffer.active.type === 'normal') {
      term.scrollLines(-lines);
      return;
    }
    const target = term.element.querySelector('.xterm-screen');
    for (let turn = 0; turn < Math.abs(lines); turn += 1) {
      const deltaY = lines > 0 ? -1 : 1;
      const init = { deltaY, deltaMode: WheelEvent.DOM_DELTA_LINE, clientX: x, clientY: y, bubbles: true, cancelable: true };
      target.dispatchEvent(new WheelEvent('wheel', init));
    }
  }

  // After a quick swipe the history goes on, slowing, until it stops or a finger holds it.
  fling(speed, touch) {
    if (Math.abs(speed) < FLING) return;
    this.flingAt = { rest: touch.rest };
    let last = performance.now();
    let current = within(speed, -FASTEST, FASTEST);
    const step = (now) => {
      const next = flung(current, Math.max(0, now - last));
      if (next === null || this.term === null) {
        this.frame = 0;
        return;
      }
      this.scroll(next.distance, touch.x, touch.y);
      [last, current] = [now, next.speed];
      this.frame = requestAnimationFrame(step);
    };
    this.frame = requestAnimationFrame(step);
  }

  stopFling() {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
  }

  // Copy and Select all above the selection, at `at`.
  show(at) {
    this.hide();
    const menu = document.createElement('div');
    menu.className = 'terminal-touch-menu';
    menu.setAttribute('role', 'toolbar');
    menu.setAttribute('aria-label', 'Selected text');
    const copy = this.action('Copy', () => this.copy(at));
    const all = this.action('Select all', () => this.term.selectAll());
    menu.append(copy, all);
    document.body.append(menu);
    const left = within(at.x, menu.offsetWidth / 2 + EDGE, innerWidth - menu.offsetWidth / 2 - EDGE);
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(Math.max(at.y, menu.offsetHeight + 2 * EDGE))}px`;
    this.menu = menu;
  }

  action(label, act) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.addEventListener('pointerdown', (event) => event.preventDefault());
    button.addEventListener('mousedown', (event) => event.preventDefault());
    button.addEventListener('click', act);
    return button;
  }

  async copy(at) {
    const text = this.term.getSelection();
    this.hide();
    const made = await copyText(text);
    this.say(made ? 'Copied' : COPY_REFUSED, at, !made);
  }

  hide() {
    this.menu?.remove();
    this.menu = null;
  }

  dispose() {
    if (this.touch !== null) clearTimeout(this.touch.press);
    this.touch = null;
    this.stopFling();
    this.hide();
    for (const unbind of this.unbind) unbind();
    this.selected.dispose();
    this.term = null;
  }
}

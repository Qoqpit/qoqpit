// The mouse in the terminal view beside the program's own use of it: a web address, or a
// link the program marks as one (OSC 8), is underlined under the pointer and opens in a new
// tab on a click with the link key, ⌘ on a Mac and Control elsewhere, while a plain click
// goes to the program; text selected by dragging is copied when the drag ends, unless the
// setting `kernel.terminalCopyOnDrag` is off, and "Copied" shows by the pointer. Where the
// program takes the mouse, a drag with the selection key, Option on a Mac and Shift
// elsewhere, still selects. The functions above `TerminalMouse` know nothing of the page.

import { WebLinksAddon } from './vendor/xterm/addon-web-links.js';

export const COPY_SETTING = 'kernel.terminalCopyOnDrag';
const SHOWN = 1200;
const DRAG = 4;
const EDGE = 8;
let refusalSaid = false;

// Whether `text` is a web address, the only kind a link in the terminal opens.
export function isWebAddress(text) {
  try {
    const { protocol } = new URL(text);
    return protocol === 'http:' || protocol === 'https:';
  } catch {
    return false;
  }
}

// Whether a click opens the link under it: with ⌘ on a Mac, Control elsewhere.
export function opensLink(event, mac) {
  return mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
}

// What the pointer says over a link.
export function linkHint(mac) {
  return mac ? '⌘-click to open the link' : 'Ctrl+click to open the link';
}

// What the view says once when the browser refuses the clipboard.
export function refusalText(mac) {
  return `The browser did not let the page copy. The text stays selected: copy it with ${mac ? '⌘C' : 'Ctrl+C'}.`;
}

// Open a web address in a new tab that has no hold on this page; anything else stays text.
export function openLink(uri, open = window.open) {
  if (!isWebAddress(uri)) return false;
  open.call(window, uri, '_blank', 'noopener,noreferrer');
  return true;
}

// `value` kept between `low` and `high`, or `low` when there is no room.
export function within(value, low, high) {
  return Math.max(low, Math.min(value, high));
}

// A drag: the left button pressed and moved beyond a few pixels before it was let go.
export function dragged(start, end) {
  return start !== null && Math.hypot(end.x - start.x, end.y - start.y) >= DRAG;
}

export class TerminalMouse {
  // `term` is the view's xterm.js terminal drawn in `screen`; `copyOnDrag()` reads the
  // setting; `clipboard` writes text, the browser's unless a test gives another.
  constructor({ term, screen, mac, copyOnDrag, clipboard = navigator.clipboard }) {
    this.term = term;
    this.screen = screen;
    this.mac = mac;
    this.copyOnDrag = copyOnDrag;
    this.clipboard = clipboard;
    this.start = null;
    this.bubble = null;
    term.options.macOptionClickForcesSelection = true;
    term.options.linkHandler = {
      activate: (event, uri) => this.activate(event, uri),
      hover: (event, uri) => this.hover(uri),
      leave: () => this.leave(),
      allowNonHttpProtocols: false,
    };
    term.loadAddon(new WebLinksAddon((event, uri) => this.activate(event, uri), {
      hover: (event, uri) => this.hover(uri),
      leave: () => this.leave(),
    }));
    this.down = (event) => { this.start = event.button === 0 ? { x: event.clientX, y: event.clientY } : null; };
    this.up = (event) => this.ended(event);
    screen.addEventListener('mousedown', this.down, true);
    document.addEventListener('mouseup', this.up, true);
  }

  activate(event, uri) {
    if (opensLink(event, this.mac)) openLink(uri);
  }

  hover(uri) {
    if (isWebAddress(uri)) this.screen.title = `${uri}\n${linkHint(this.mac)}`;
  }

  leave() {
    this.screen.removeAttribute('title');
  }

  // At the end of a drag, once xterm.js has its selection, copy it.
  ended(event) {
    const start = this.start;
    this.start = null;
    const end = { x: event.clientX, y: event.clientY };
    if (event.button !== 0 || !dragged(start, end) || !this.copyOnDrag()) return;
    setTimeout(() => this.copy(end), 0);
  }

  async copy(at) {
    if (this.term === null || !this.term.hasSelection()) return;
    const text = this.term.getSelection();
    if (text === '') return;
    try {
      await this.clipboard.writeText(text);
    } catch {
      if (!refusalSaid) this.show(refusalText(this.mac), at, true);
      refusalSaid = true;
      return;
    }
    this.show('Copied', at, false);
  }

  show(text, at, refusal) {
    this.bubble?.remove();
    const bubble = document.createElement('div');
    bubble.className = refusal ? 'terminal-copied refused' : 'terminal-copied';
    bubble.setAttribute('role', 'status');
    bubble.textContent = text;
    document.body.append(bubble);
    bubble.style.left = `${Math.round(within(at.x, bubble.offsetWidth / 2 + EDGE, innerWidth - bubble.offsetWidth / 2 - EDGE))}px`;
    bubble.style.top = `${Math.round(Math.max(at.y, bubble.offsetHeight + 2 * EDGE))}px`;
    this.bubble = bubble;
    setTimeout(() => bubble.remove(), refusal ? 4 * SHOWN : SHOWN);
  }

  dispose() {
    this.screen.removeEventListener('mousedown', this.down, true);
    document.removeEventListener('mouseup', this.up, true);
    this.bubble?.remove();
    this.term = null;
  }
}

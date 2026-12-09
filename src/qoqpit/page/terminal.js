// The terminal view: a session's terminal, drawn by xterm.js, fed by the kernel's
// kernel.terminals.output notifications and typed into through kernel.terminals.send. The
// functions and classes above `TerminalView` hold its logic and know nothing of the page;
// `TerminalView` draws them.

import { UNREACHABLE } from './api.js';
import { TerminalKeys } from './terminal-keys.js';
import { TerminalMouse } from './terminal-mouse.js';
import { TerminalTouch, pasteClipboard } from './terminal-touch.js';
import { FitAddon } from './vendor/xterm/addon-fit.js';
import { Terminal } from './vendor/xterm/xterm.js';

export const OUTPUT = 'kernel.terminals.output';
export const TERMINAL_TOPICS = ['kernel.terminals.changed'];
const PLACE_UNREACHABLE = -32001;
const TERMINAL_NOT_FOUND = -32003;
const ENDED_STATES = new Set(['ended', 'interrupted']);
const SCROLLBACK = 5000;

// Whether the session has a terminal to show: its harness declares one and the kernel
// named the session's terminal. A plain terminal (plain-terminals.js) is one.
export function hasTerminal(session, harnesses) {
  if (session === null || session.terminal === null) return false;
  if (session.plain) return true;
  return harnesses.find((harness) => harness.id === session.harness)?.capabilities.terminal === true;
}

export function terminalOf(session) {
  return { place: session.place, name: session.terminal };
}

export function sameTerminal(a, b) {
  if (a === null || b === null) return a === b;
  return a.place === b.place && a.name === b.name;
}

export function toBase64(bytes) {
  let text = '';
  for (const byte of bytes) text += String.fromCharCode(byte);
  return btoa(text);
}

export function fromBase64(text) {
  return Uint8Array.from(atob(text), (char) => char.charCodeAt(0));
}

// What xterm.js gives as typed: text, sent as UTF-8, or a binary string, such as a mouse
// report in the old encoding, sent as the bytes it holds.
export const typedText = (text) => new TextEncoder().encode(text);
export const typedBinary = (text) => Uint8Array.from(text, (char) => char.charCodeAt(0) & 0xff);

// What the view does with its terminal's notifications: a screen replaces what it shows,
// output is added to it, and a character cut between two notifications is drawn whole.
export class TerminalFeed {
  constructor() {
    this.decoder = new TextDecoder();
  }

  take(output) {
    const reset = Boolean(output.screen || output.screenTooLarge);
    const ended = Boolean(output.ended);
    if (reset) this.decoder = new TextDecoder();
    const text = this.decoder.decode(fromBase64(output.data), { stream: !ended });
    return { reset, text, ended };
  }
}

// Input in the order typed, one request at a time; what is typed while one is on its way
// goes together in the next. `failed` learns of a request the kernel refused.
export class InputQueue {
  constructor(send, failed) {
    this.send = send;
    this.failed = failed;
    this.waiting = [];
    this.sending = false;
  }

  push(bytes) {
    this.waiting.push(bytes);
    if (!this.sending) this.flush();
  }

  clear() {
    this.waiting = [];
  }

  async flush() {
    this.sending = true;
    while (this.waiting.length > 0) {
      const data = joined(this.waiting);
      this.waiting = [];
      try {
        await this.send(data);
      } catch (error) {
        this.failed(error);
      }
    }
    this.sending = false;
  }
}

function joined(chunks) {
  const data = new Uint8Array(chunks.reduce((length, chunk) => length + chunk.length, 0));
  let at = 0;
  for (const chunk of chunks) {
    data.set(chunk, at);
    at += chunk.length;
  }
  return data;
}

// The sizes the view sends: always when it is shown again (`again`), since another window
// may have resized the terminal meanwhile, and otherwise only a size that changed.
export class SizeKeeper {
  constructor() {
    this.sent = null;
  }

  next(size, again) {
    if (!again && this.sent !== null && this.sent.width === size.width && this.sent.height === size.height) {
      return null;
    }
    this.sent = size;
    return size;
  }

  forget() {
    this.sent = null;
  }
}

// What a key does beside the terminal. Outside macOS, Control+C over a selection copies it
// and Control+V or Shift+Insert leaves pasting to the browser, as a terminal there does;
// on macOS, Command+C and Command+V reach the browser by themselves.
export function clipboardKey(event, mac, selected) {
  if (mac || event.type !== 'keydown' || event.altKey || event.metaKey) return null;
  if (event.ctrlKey && !event.shiftKey && event.code === 'KeyC' && selected) return 'copy';
  if (event.ctrlKey && event.code === 'KeyV') return 'paste';
  if (event.shiftKey && !event.ctrlKey && event.code === 'Insert') return 'paste';
  return null;
}

// What the view says over its terminal, or null while it shows the terminal as it is.
// `phase` is where its watch is: watching, live, partial (the screen was too large to be
// sent, and output follows), reconnecting, ended, unreachable or failed. A plain
// terminal's shell that ended can be started again (`restartable`).
export function noticeOf(phase, detail, sessionEnded, restartable = false) {
  if (restartable && phase === 'ended') return { text: 'The shell has ended.', retry: true, action: 'Start again' };
  if (sessionEnded || phase === 'ended') return { text: 'This terminal has ended.', retry: false };
  if (phase === 'reconnecting') return { text: 'Reconnecting…', retry: false };
  if (phase === 'partial') {
    return { text: 'The screen is too large to show; what the terminal writes now is shown.', retry: false };
  }
  if (phase === 'unreachable') {
    return { text: `The place cannot be reached: ${detail ?? 'no reason given'}`, retry: true };
  }
  if (phase === 'failed') return { text: detail, retry: true };
  return null;
}

export function phaseOfError(error) {
  if (error.code === TERMINAL_NOT_FOUND) return ['ended', null];
  if (error.code === PLACE_UNREACHABLE) return ['unreachable', error.reason];
  if (error.code === UNREACHABLE) return ['reconnecting', null];
  return ['failed', error.reason ? `${error.message}: ${error.reason}` : error.message];
}

function isMac() {
  return /Mac|iPhone|iPad/.test(navigator.userAgentData?.platform ?? navigator.platform);
}

// One terminal drawn in `root`. With `events`, it takes the kernel's notifications and
// events itself; without, its owner hands them on (terminal-tabs.js). `printed` learns of
// output beyond the screen the kernel first sends; `copyOnDrag()` whether a selection made
// by dragging is copied (terminal-mouse.js). On a touch screen a row of keys sits under the
// screen (terminal-keys.js), and a finger scrolls, selects and gives the keyboard
// (terminal-touch.js).
export class TerminalView {
  constructor({ kernel, root, mac = isMac(), events = true, printed = () => {}, copyOnDrag = () => true }) {
    this.kernel = kernel;
    this.copyOnDrag = copyOnDrag;
    this.root = root;
    this.mac = mac;
    this.printed = printed;
    this.ref = null;
    this.plain = null;
    this.visible = false;
    this.displayed = false;
    this.attached = false;
    this.sessionEnded = false;
    this.phase = 'watching';
    this.detail = null;
    this.term = null;
    this.tmuxReplies = false;
    this.painting = 0;
    this.feed = new TerminalFeed();
    this.sizes = new SizeKeeper();
    this.generation = 0;
    this.input = this.typist();
    this.screen = element('div', 'terminal-screen');
    this.notice = element('div', 'terminal-notice');
    this.notice.setAttribute('role', 'status');
    this.keys = new TerminalKeys({
      send: (text) => this.type(typedText(text)),
      paste: (button) => pasteClipboard(this.term, button, (text, at) => this.mouse?.show(text, at, true)),
      application: () => this.term?.modes.applicationCursorKeysMode ?? false,
    });
    root.append(this.screen, this.keys.row, this.notice);
    if (events) {
      kernel.onNotification(OUTPUT, (output) => this.output(output));
      kernel.on('kernel.terminals.changed', (change) => this.changed(change));
      kernel.onReady(() => this.watch());
      kernel.onStatus((status) => status === 'unreachable' && this.lost());
    }
    this.resizes = new ResizeObserver(() => this.fit(false));
    this.resizes.observe(this.screen);
    this.again = () => this.fit(true);
    document.addEventListener('visibilitychange', this.again);
    this.restyle = () => this.appearance();
    this.themes = new MutationObserver(this.restyle);
    this.themes.observe(document.documentElement, { attributes: true });
    document.addEventListener('qoqpit:appearance', this.restyle);
    this.drawNotice();
  }

  // Show the terminal of `session`, or none for null; `visible` says whether the view is
  // on the page. A hidden view watches nothing and sends no size. A view `visible` but not
  // `displayed`, behind another tab, watches its terminal and keeps its size and screen.
  show(session, visible, displayed = visible) {
    const ref = session === null ? null : terminalOf(session);
    const moved = !sameTerminal(ref, this.ref);
    const shown = visible && ref !== null;
    if (this.visible && (moved || !shown)) this.leave();
    if (moved) {
      this.ref = ref;
      this.generation += 1;
      this.input = this.typist();
      this.feed = new TerminalFeed();
      this.sizes.forget();
      this.term?.write('\x1bc');
      this.phase = 'watching';
    }
    this.sessionEnded = session !== null && ENDED_STATES.has(session.state);
    this.plain = session?.plain ? session.id : null;
    const appeared = shown && (moved || !this.visible);
    const uncovered = shown && displayed && !this.displayed;
    this.visible = shown;
    this.displayed = shown && displayed;
    if (appeared) {
      this.open();
      this.watch();
    } else if (uncovered) {
      this.attach();
      this.fit(true);
    }
    this.drawNotice();
  }

  // The terminal is made at once, and drawn into the page the first time it is displayed:
  // xterm.js keeps what is written to it before.
  open() {
    if (this.term !== null) {
      this.attach();
      return;
    }
    this.term = new Terminal({
      cursorBlink: true,
      scrollback: SCROLLBACK,
      fontFamily: this.token('--font-mono') || 'monospace',
      fontSize: this.fontSize(),
      theme: this.theme(),
    });
    this.fitter = new FitAddon();
    this.term.loadAddon(this.fitter);
    this.mouse = new TerminalMouse({ term: this.term, screen: this.screen, mac: this.mac, copyOnDrag: this.copyOnDrag });
    this.touch = new TerminalTouch({ term: this.term, screen: this.screen, say: (text, at, refused) => this.mouse.show(text, at, refused) });
    this.attach();
    const handled = (accept) => (params) => this.tmuxReplies && accept(params[0]);
    this.term.parser.registerCsiHandler({ final: 'n' }, handled((mode) => mode === 5 || mode === 6));
    const attributes = handled((mode) => mode === 0);
    this.term.parser.registerCsiHandler({ final: 'c' }, attributes);
    this.term.parser.registerCsiHandler({ prefix: '>', final: 'c' }, attributes);
    this.term.onData((text) => this.type(typedText(this.keys.typed(text))));
    this.term.onBinary((text) => this.type(typedBinary(text)));
    this.term.attachCustomKeyEventHandler((event) => this.key(event));
  }

  attach() {
    if (this.attached || !this.displayed || this.term === null) return;
    this.attached = true;
    this.term.open(this.screen);
  }

  // Leave the terminal and let go of everything the view holds.
  dispose() {
    if (this.visible) this.leave();
    this.visible = false;
    this.displayed = false;
    this.generation += 1;
    this.resizes.disconnect();
    this.themes.disconnect();
    document.removeEventListener('visibilitychange', this.again);
    document.removeEventListener('qoqpit:appearance', this.restyle);
    this.mouse?.dispose();
    this.touch?.dispose();
    this.term?.dispose();
    this.term = null;
  }

  // Input for the terminal shown now: what fails on its way changes this view only while
  // it still shows that terminal, and nothing typed for it goes to another.
  typist() {
    const { ref, generation } = this;
    return new InputQueue(
      (data) => this.kernel.call('kernel.terminals.send', { ...ref, data: toBase64(data) }),
      (error) => generation === this.generation && this.setPhase(...phaseOfError(error)),
    );
  }

  // Watch the terminal shown; a plain terminal's shell that is gone or has ended is started
  // again first, empty in its folder.
  async watch() {
    if (!this.visible) return;
    const { ref, generation, plain } = this;
    try {
      if (plain !== null) await this.kernel.call('kernel.plainTerminals.open', { id: plain });
      if (generation !== this.generation) return;
      await this.kernel.call('kernel.terminals.watch', ref);
    } catch (error) {
      if (generation === this.generation) this.setPhase(...phaseOfError(error));
      return;
    }
    if (generation === this.generation) this.fit(true);
  }

  leave() {
    this.input.clear();
    if (this.ref === null || this.kernel.status !== 'connected') return;
    this.kernel.call('kernel.terminals.unwatch', this.ref).catch(() => {});
  }

  lost() {
    if (this.visible && this.phase !== 'ended') this.setPhase('reconnecting');
  }

  output(output) {
    if (!this.visible || !sameTerminal(output, this.ref)) return;
    const { reset, text, ended } = this.feed.take(output);
    if (output.screenTooLarge) this.setPhase('partial');
    else if (reset) this.setPhase('live');
    if (reset) this.paint(text, output.tmux);
    else this.term.write(text);
    if (!reset && text !== '') this.printed();
    if (ended) this.setPhase('ended');
  }

  paint(text, tmux) {
    this.painting += 1;
    // The parser must see the geometry and reply policy of this snapshot before its bytes.
    this.term.write('', () => {
      this.tmuxReplies = tmux != null;
      if (tmux != null) this.term.resize(tmux.width, tmux.height);
    });
    this.term.write(`\x18\x1bc${text}`, () => {
      this.painting -= 1;
      if (!this.painting) this.fit(false);
    });
  }

  changed(change) {
    if (!this.visible || !sameTerminal(change, this.ref)) return;
    if (change.change === 'started') {
      this.generation += 1;
      this.input.clear();
      this.input = this.typist();
      this.setPhase('watching');
      this.watch();
    } else {
      this.setPhase('ended');
    }
  }

  ended() {
    return this.sessionEnded || this.phase === 'ended';
  }

  type(bytes) {
    if (this.ref !== null && !this.ended()) this.input.push(bytes);
  }

  key(event) {
    const action = clipboardKey(event, this.mac, this.term.hasSelection());
    if (action === 'copy') {
      navigator.clipboard.writeText(this.term.getSelection()).catch(() => {});
      this.term.clearSelection();
    }
    return action === null;
  }

  // Fit the terminal to the view and send its size, while the view and the page are shown.
  fit(again) {
    if (!this.displayed || this.term === null || document.hidden || this.ended()) return;
    const size = this.fitter.proposeDimensions();
    if (size === undefined || !(size.cols > 0 && size.rows > 0)) return;
    if (!this.painting && (size.cols !== this.term.cols || size.rows !== this.term.rows)) {
      this.term.resize(size.cols, size.rows);
    }
    const sent = this.sizes.next({ width: size.cols, height: size.rows }, again);
    if (sent === null) return;
    const { generation } = this;
    this.kernel.call('kernel.terminals.resize', { ...this.ref, ...sent })
      .catch(() => generation === this.generation && this.sizes.forget());
  }

  setPhase(phase, detail = null) {
    this.phase = phase;
    this.detail = detail;
    this.drawNotice();
  }

  drawNotice() {
    const notice = this.visible ? noticeOf(this.phase, this.detail, this.sessionEnded, this.plain !== null) : null;
    this.notice.hidden = notice === null;
    this.root.classList.toggle('ended', this.ended());
    this.keys.enable(!this.ended());
    if (this.term !== null) this.term.options.disableStdin = this.ended();
    if (notice === null) return;
    const parts = [element('span', 'terminal-notice-text', notice.text)];
    if (notice.retry) {
      const retry = element('button', 'terminal-retry', notice.action ?? 'Try again');
      retry.type = 'button';
      retry.addEventListener('click', () => {
        this.setPhase('watching');
        this.watch();
      });
      parts.push(retry);
    }
    this.notice.replaceChildren(...parts);
  }

  // The page's text size and theme, read again whenever they change.
  appearance() {
    if (this.term === null) return;
    const fontSize = this.fontSize();
    if (fontSize !== this.term.options.fontSize) this.term.options.fontSize = fontSize;
    this.term.options.theme = this.theme();
    this.fit(false);
  }

  fontSize() {
    return Number.parseFloat(getComputedStyle(this.root).fontSize);
  }

  theme() {
    return {
      background: this.token('--terminal-surface'),
      foreground: this.token('--terminal-text'),
      cursor: this.token('--terminal-text'),
      selectionBackground: this.token('--terminal-selection'),
    };
  }

  token(name) {
    return getComputedStyle(this.root).getPropertyValue(name).trim();
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

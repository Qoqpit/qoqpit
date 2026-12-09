// The row of keys under the terminal on a touch screen, for the keys a phone's keyboard
// lacks: Esc, Tab, Ctrl, the arrows and Enter, each sending what a keyboard would, and Paste,
// which pastes the clipboard as the program asked to be given a paste. Ctrl holds for the
// next key, from the row or from the phone's keyboard, and lets go after it. The row shows
// only where the device's main pointer is a finger (terminal-touch.css), and a tap on it
// leaves the keyboard where it is. The functions above `TerminalKeys` know nothing of the page.

export const KEYS = [
  { id: 'escape', label: 'Esc', name: 'Escape' },
  { id: 'tab', label: 'Tab', name: 'Tab' },
  { id: 'ctrl', label: 'Ctrl', name: 'Control, for the next key' },
  { id: 'left', label: '←', name: 'Left arrow' },
  { id: 'up', label: '↑', name: 'Up arrow' },
  { id: 'down', label: '↓', name: 'Down arrow' },
  { id: 'right', label: '→', name: 'Right arrow' },
  { id: 'enter', label: 'Enter', name: 'Enter' },
  { id: 'paste', label: 'Paste', name: 'Paste' },
];
const ARROWS = { up: 'A', down: 'B', right: 'C', left: 'D' };
const PLAIN = { escape: '\x1b', tab: '\t', enter: '\r' };
// The characters that Control turns into one of the first 32 codes, and Control with `?`.
const CONTROLLED = '@abcdefghijklmnopqrstuvwxyz[\\]^_';

// What the key `id` of the row sends: an arrow as the program's cursor mode wants it
// (`application`), and with Control as xterm sends it; Control changes nothing of the others,
// as on a keyboard.
export function keyText(id, { ctrl = false, application = false } = {}) {
  if (id in ARROWS) {
    if (ctrl) return `\x1b[1;5${ARROWS[id]}`;
    return `\x1b${application ? 'O' : '['}${ARROWS[id]}`;
  }
  return PLAIN[id] ?? null;
}

// What one character typed with Control sends, or null when Control does nothing to it.
export function controlled(text) {
  if (text === ' ') return '\x00';
  if (text === '?') return '\x7f';
  const at = text.length === 1 ? CONTROLLED.indexOf(text.toLowerCase()) : -1;
  return at < 0 ? null : String.fromCharCode(at);
}

export class TerminalKeys {
  // `send(text)` gives the terminal what a key sends, `paste()` pastes the clipboard, and
  // `application()` says whether the program asked for the arrows in application mode.
  constructor({ send, paste, application }) {
    this.send = send;
    this.paste = paste;
    this.application = application;
    this.ctrl = false;
    this.row = document.createElement('div');
    this.row.className = 'terminal-keys';
    this.row.setAttribute('role', 'toolbar');
    this.row.setAttribute('aria-label', 'Terminal keys');
    this.buttons = new Map(KEYS.map((key) => [key.id, this.button(key)]));
    this.row.append(...this.buttons.values());
    // The keyboard stays with the terminal: no button of the row takes the focus.
    this.row.addEventListener('pointerdown', (event) => event.preventDefault());
    this.row.addEventListener('mousedown', (event) => event.preventDefault());
  }

  button(key) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `terminal-key key-${key.id}`;
    button.textContent = key.label;
    button.setAttribute('aria-label', key.name);
    if (key.id === 'ctrl') button.setAttribute('aria-pressed', 'false');
    button.addEventListener('click', () => this.press(key.id));
    return button;
  }

  press(id) {
    if (id === 'ctrl') {
      this.hold(!this.ctrl);
    } else if (id === 'paste') {
      this.paste(this.buttons.get('paste'));
    } else {
      this.send(keyText(id, { ctrl: this.ctrl, application: this.application() }));
      this.hold(false);
    }
  }

  // What the phone's keyboard typed, changed by a Control that holds: one character becomes
  // its control code and lets Control go; anything longer, such as a paste, goes as it is.
  typed(text) {
    if (!this.ctrl || [...text].length !== 1) return text;
    this.hold(false);
    return controlled(text) ?? text;
  }

  hold(on) {
    this.ctrl = on;
    this.buttons.get('ctrl').setAttribute('aria-pressed', String(on));
  }

  enable(enabled) {
    for (const button of this.buttons.values()) button.disabled = !enabled;
    if (!enabled) this.hold(false);
  }
}

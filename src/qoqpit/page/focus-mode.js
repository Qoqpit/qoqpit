// Focus mode, as the Ona cockpit's: the chosen session alone on the page, its chat, terminal,
// note and files as they were, without the sidebar, and the browser on the full screen. The
// head's Focus button, its key (shortcut-keys.js, shortcuts.js), Escape and leaving the
// browser's full screen leave it, as a toast says on entering. Where the browser refuses the
// full screen, as a telephone or an embedded page does, the page still hides the rest and
// says nothing of it. It lasts only while on: a reload shows the ordinary page, and the
// sidebar's own collapsed state (sidebar-frame.js) is never touched.

import { icon } from './icons.js';
import { ariaKeys, keyLabel, keysOf, keysText } from './shortcut-keys.js';
import { showToast } from './toast.js';

const FIELDS = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';
const ENTER = 'Focus mode: only this session, full screen';
const LEAVE = 'Exit focus mode';

// The keys that leave focus mode, as a tooltip and the toast say them: Alt+F, Alt+' or Esc.
function leaving() {
  const keys = [...keysOf('focus').map(keyLabel), 'Esc'];
  return `${keys.slice(0, -1).join(', ')} or ${keys.at(-1)}`;
}

export class FocusMode {
  // `main` is the main area (main-area.js), whose head holds the button; `box` the message
  // field, where Escape stops a working agent first.
  constructor({ root, main, box }) {
    this.root = root;
    this.main = main;
    this.box = box;
    this.on = false;
    this.full = false;
    this.button = root.querySelector('#focus-mode');
    this.button.addEventListener('click', () => this.toggle());
    main.onChange(() => this.follow());
    // Why: only a full screen this focus mode was given is left with it; the change of one
    // left just before is told late, after focus mode may have been entered again.
    document.addEventListener('fullscreenchange', () => {
      if (!this.on) return;
      if (document.fullscreenElement !== null) this.full = true;
      else if (this.full) this.leave();
    });
    window.addEventListener('keydown', (event) => this.escape(event));
    this.follow();
  }

  // Whether a session is shown, which focus mode needs.
  shown() {
    return this.main.tab === null && this.main.session !== null;
  }

  toggle() {
    if (this.on) this.leave();
    else this.enter();
  }

  enter() {
    if (this.on || !this.shown()) return;
    this.on = true;
    this.full = false;
    this.draw();
    showToast(`Focus mode. Leave with ${leaving()}.`, { icon: 'collapse' });
    // Why: a refusal is the browser's to say; the page alone is focus mode enough. A full
    // screen granted after focus mode was left is given back at once.
    const asked = document.documentElement.requestFullscreen?.();
    asked?.then(() => this.on || this.exitFullscreen(), () => {});
  }

  leave() {
    if (!this.on) return;
    this.on = false;
    this.draw();
    this.exitFullscreen();
  }

  exitFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  }

  // After the main area was drawn: the button while a session is shown, and focus mode left
  // once none is.
  follow() {
    if (this.on && !this.shown()) this.leave();
    else this.draw();
  }

  // Escape leaves focus mode when nothing else took it: no window or menu is open, it was not
  // pressed in the terminal or in a field of its own, and the message field did not stop the
  // agent with it.
  escape(event) {
    if (!this.on || event.code !== 'Escape' || event.defaultPrevented || event.repeat) return;
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (document.querySelector('dialog[open], .menu:not([hidden])')) return;
    const { target } = event;
    if (target.closest?.('.xterm') || (target !== this.box && target.closest?.(FIELDS))) return;
    event.preventDefault();
    this.leave();
  }

  draw() {
    this.root.classList.toggle('focus-mode', this.on);
    this.button.hidden = !this.shown();
    this.button.replaceChildren(icon(this.on ? 'collapse' : 'focus'));
    const keys = keysText('focus');
    this.button.title = this.on ? `${LEAVE} (${leaving()})` : `${ENTER} (${keys})`;
    this.button.setAttribute('aria-label', this.on ? LEAVE : ENTER);
    this.button.setAttribute('aria-pressed', String(this.on));
    this.button.setAttribute('aria-keyshortcuts', this.on ? `${ariaKeys('focus')} Escape` : ariaKeys('focus'));
  }
}

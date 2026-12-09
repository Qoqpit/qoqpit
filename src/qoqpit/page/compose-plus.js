// The plus at the start of the message field's row, as the Ona cockpit's: a menu over it with
// Attach a file and what else the session shown offers (Fork the conversation, from fork.js,
// and Create side chat, from side-chat.js).
// A click leaves the focus in the field, so that a phone keeps its keyboard; opened from the
// keys, the menu takes the focus on its first row. Escape, a click outside, a resize and a
// scroll of what holds the plus close it.

import { Menu } from './menu.js';

export const PLUS_LABEL = 'Attach a file or fork the conversation';
export const PLUS_MENU = 'Attach or start';

export class PlusMenu {
  // `button` is the plus; `attach()` opens the file chooser, `limit()` says what may be
  // attached, and `offers()` gives the rows after Attach a file ({ label, icon, action }).
  constructor({ button, attach, limit = () => null, offers = () => [] }) {
    Object.assign(this, { button, attach, limit, offers });
    this.menu = new Menu();
    this.menu.node.classList.add('plus-menu');
    this.menu.node.addEventListener('pointerdown', (event) => event.preventDefault());
    button.title = PLUS_LABEL;
    button.setAttribute('aria-label', PLUS_LABEL);
    button.setAttribute('aria-haspopup', 'menu');
    button.setAttribute('aria-expanded', 'false');
    button.addEventListener('pointerdown', (event) => event.preventDefault());
    button.addEventListener('click', (event) => this.open(event.detail === 0));
    // Escape closes the menu before the field takes it, where it would stop the agent.
    document.addEventListener('keydown', (event) => {
      if (!this.menu.open || event.code !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      this.menu.close(false);
    }, true);
    // The conversation scrolls as the agent writes, which does not move the plus.
    document.addEventListener('scroll', (event) => {
      if (this.menu.open && event.target.contains?.(button)) this.menu.close(false);
    }, true);
  }

  open(keys) {
    const attach = { label: 'Attach a file', icon: 'paperclip', description: this.limit(), action: () => this.attach() };
    const items = [attach, ...this.offers()];
    this.menu.show({ anchor: this.button, label: PLUS_MENU, items, above: true, focus: keys });
  }

  close() {
    this.menu.close(false);
  }
}

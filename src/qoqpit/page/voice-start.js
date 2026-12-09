// The way the conversation listens, chosen as it starts: a small window over the message
// box with Manual and Auto, set from the settings and changed for this conversation only,
// and Start talking. `modeChoice` is the pair of choices, which the Voice settings use too.

const LABELS = { manual: 'Manual', auto: 'Auto' };

// What Manual and Auto do, with the pause that ends a turn in Auto, in seconds.
export function modesNote(pause) {
  return `Manual listens after a tap or Space. Auto listens by itself and sends after a ${Number(pause)}-second pause.`;
}

// The two ways of listening as a segmented choice, named by the element `labelledBy`;
// `onChoose(mode)` learns of a choice, and `set(mode)` shows one.
export function modeChoice({ labelledBy, chosen, onChoose }) {
  const node = element('div', 'segmented voice-mode');
  node.setAttribute('role', 'radiogroup');
  node.setAttribute('aria-labelledby', labelledBy);
  const buttons = Object.entries(LABELS).map(([mode, text]) => {
    const button = element('button', '', text);
    button.type = 'button';
    button.dataset.mode = mode;
    button.setAttribute('role', 'radio');
    button.addEventListener('click', () => onChoose(mode));
    return button;
  });
  const set = (mode) => {
    for (const button of buttons) {
      const on = button.dataset.mode === mode;
      button.setAttribute('aria-checked', String(on));
      button.tabIndex = on ? 0 : -1;
    }
  };
  // The arrow keys move between the two, as in any group of radio buttons.
  node.addEventListener('keydown', (event) => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.code)) return;
    event.preventDefault();
    const other = buttons.find((button) => button.getAttribute('aria-checked') !== 'true');
    other.focus();
    onChoose(other.dataset.mode);
  });
  node.append(...buttons);
  set(chosen);
  return { node, set };
}

export class TalkStart {
  // `start(mode)` starts the conversation; `anchor` is the button the window opens from,
  // inside `parent`, which holds the window, and `above` what the window stands over, the
  // message field's card, so that it hides none of it.
  constructor({ parent, anchor, above = anchor, start }) {
    Object.assign(this, { parent, anchor, above, start });
    this.mode = 'auto';
    this.node = element('div', 'voice-start');
    this.node.hidden = true;
    this.node.setAttribute('role', 'dialog');
    this.node.setAttribute('aria-labelledby', 'voice-start-title');
    this.title = element('strong', 'voice-start-title');
    this.title.id = 'voice-start-title';
    const label = element('span', 'voice-start-label', 'Listening');
    label.id = 'voice-start-listening';
    this.choice = modeChoice({ labelledBy: label.id, chosen: this.mode, onChoose: (mode) => this.choose(mode) });
    this.note = element('p', 'voice-start-note');
    const cancel = element('button', 'small ghost', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => this.close());
    this.go = element('button', 'small primary', 'Start talking');
    this.go.type = 'button';
    this.go.addEventListener('click', () => {
      const { mode } = this;
      this.close(false);
      // The keyboard leaves the closed window at once, so the conversation's first Space is
      // not taken for a key pressed inside it.
      this.go.blur();
      this.start(mode);
    });
    const actions = element('div', 'voice-start-actions');
    actions.append(cancel, this.go);
    this.node.append(this.title, label, this.choice.node, this.note, actions);
    this.node.addEventListener('keydown', (event) => {
      if (event.code !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      this.close();
    });
    parent.ownerDocument.addEventListener('pointerdown', (event) => {
      if (!this.node.hidden && !this.node.contains(event.target) && !this.anchor.contains(event.target)) this.close(false);
    });
    parent.append(this.node);
  }

  get shown() {
    return !this.node.hidden;
  }

  // Open over the anchor for the session `name`, with the way of listening and the pause
  // the settings give.
  open({ name, mode, pause }) {
    this.title.textContent = `Talk to ${name}`;
    this.note.textContent = modesNote(pause);
    this.choose(mode);
    this.node.hidden = false;
    this.anchor.setAttribute('aria-expanded', 'true');
    this.place();
    this.go.focus();
  }

  choose(mode) {
    this.mode = mode;
    this.choice.set(mode);
  }

  // Closed, with the keyboard back on the anchor unless the person clicked elsewhere.
  close(focus = true) {
    if (this.node.hidden) return;
    this.node.hidden = true;
    this.anchor.setAttribute('aria-expanded', 'false');
    if (focus) this.anchor.focus();
  }

  // Over the message field's card, centred on the anchor and kept inside its parent.
  place() {
    const parent = this.parent.getBoundingClientRect();
    const anchor = this.anchor.getBoundingClientRect();
    const top = this.above.getBoundingClientRect().top;
    const width = this.node.offsetWidth;
    const left = anchor.left + anchor.width / 2 - width / 2 - parent.left;
    this.node.style.left = `${Math.max(8, Math.min(left, parent.width - width - 8))}px`;
    this.node.style.bottom = `${parent.bottom - top + 8}px`;
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

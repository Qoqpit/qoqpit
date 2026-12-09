// Starting a voice conversation, where its figure sits and how it listens: the popover that
// the message field's talk button opens, “Talk to <session>”, with the figure's place, Docked
// by the message field, Floating where the person moves it, or Full over the window; under
// it the way of listening, Manual, where a tap or Space opens and sends each turn, or Auto,
// where it listens by itself and sends after the pause the settings set; and Start talking.
// Both are kept for each session in this browser (`qoqpit.voicePlaces`, the 60 sessions
// talked to last), the floating figure's spot with them; the way of listening the settings
// give stands until one is chosen here. A narrow window always shows the conversation full
// (voice-orb.js).

export const PLACES = [['docked', 'Docked'], ['floating', 'Floating'], ['full', 'Full']];
export const LISTENING = [['manual', 'Manual'], ['auto', 'Auto']];
const KEY = 'qoqpit.voicePlaces';
const KEPT = 60;

function readPlaces(storage) {
  try {
    const value = JSON.parse(storage.getItem(KEY) ?? '{}');
    return value !== null && typeof value === 'object' && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
}

// What is kept for `session`: `{ place, spot, mode }`, where `spot` is the floating figure's
// top left corner as shares of the chat card's width and height, or null where it was not
// moved, and `mode` the way of listening, or null where none was chosen; Docked where no
// place was kept.
export function placeOf(storage, session) {
  const kept = readPlaces(storage)[session] ?? {};
  const place = PLACES.some(([id]) => id === kept.place) ? kept.place : 'docked';
  const mode = LISTENING.some(([id]) => id === kept.mode) ? kept.mode : null;
  const { x, y } = kept.spot ?? {};
  const share = (value) => Number.isFinite(value) && value >= 0 && value <= 1;
  return { place, spot: share(x) && share(y) ? { x, y } : null, mode };
}

// Keep `change` ({ place }, { mode } or { spot }) for `session`, which becomes the one talked
// to last.
export function keepPlace(storage, session, change) {
  const places = readPlaces(storage);
  const kept = { ...placeOf(storage, session), ...change };
  delete places[session];
  const entries = [...Object.entries(places), [session, kept]].slice(-KEPT);
  try {
    storage.setItem(KEY, JSON.stringify(Object.fromEntries(entries)));
  } catch {
    // Storage is full or off: the place holds until the page is left.
  }
}

// What Manual and Auto do, with the pause that ends a turn in Auto, in seconds.
export function modesNote(pause) {
  return `Manual listens after a tap or Space. Auto listens by itself and sends after a ${Number(pause)}-second pause.`;
}

// A choice of `options` ([id, text]) as segmented radio buttons named `name`, the arrow keys
// moving between them: `node`, `chosen`, and `choose(id)`, which shows one.
function segmented(name, options, className) {
  const label = element('p', 'voice-start-label', name);
  label.id = `voice-start-${name.toLowerCase()}`;
  const node = element('div', `segmented ${className}`);
  node.setAttribute('role', 'radiogroup');
  node.setAttribute('aria-labelledby', label.id);
  const choice = { label, node, chosen: options[0][0] };
  const buttons = options.map(([id, text]) => {
    const button = element('button', '', text);
    button.type = 'button';
    button.dataset.choice = id;
    button.setAttribute('role', 'radio');
    button.addEventListener('click', () => choice.choose(id));
    return button;
  });
  choice.choose = (id) => {
    choice.chosen = id;
    for (const button of buttons) {
      const on = button.dataset.choice === id;
      button.setAttribute('aria-checked', String(on));
      button.tabIndex = on ? 0 : -1;
    }
  };
  node.addEventListener('keydown', (event) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const at = options.findIndex(([id]) => id === choice.chosen);
    const next = options[(at + step + options.length) % options.length][0];
    choice.choose(next);
    buttons.find((button) => button.dataset.choice === next).focus();
  });
  node.append(...buttons);
  return choice;
}

// The popover over the talk button `anchor`: `start(place, mode)` starts the conversation
// with the place and the way of listening chosen. Esc, Cancel and a press beside it close it
// and leave everything as it was.
export class VoiceStart {
  constructor({ anchor, start }) {
    this.anchor = anchor;
    this.start = start;
    this.node = element('div', 'voice-start');
    this.node.setAttribute('role', 'dialog');
    this.node.hidden = true;
    this.title = element('h3', 'voice-start-title');
    this.title.id = 'voice-start-title';
    this.node.setAttribute('aria-labelledby', this.title.id);
    this.listening = segmented('Listening', LISTENING, 'voice-start-modes');
    this.modes = element('p', 'voice-start-note');
    this.places = segmented('Figure', PLACES, 'voice-start-places');
    const note = element('p', 'voice-start-note', 'Kept for this session. A narrow window always uses Full.');
    const cancel = element('button', 'ghost', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => this.close());
    this.go = element('button', 'primary', 'Start talking');
    this.go.type = 'button';
    this.go.addEventListener('click', () => {
      const place = this.places.chosen;
      const mode = this.listening.chosen;
      this.close(false);
      // The keyboard leaves the closed popover at once, so that the conversation's first Space
      // is not taken for a key pressed inside it.
      this.go.blur();
      this.start(place, mode);
    });
    const actions = element('div', 'voice-start-actions');
    actions.append(cancel, this.go);
    this.node.append(this.title, this.places.label, this.places.node, note, this.listening.label, this.listening.node, this.modes, actions);
    this.node.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      this.close();
    });
    this.outside = (event) => {
      if (!this.node.contains(event.target) && !anchor.contains(event.target)) this.close(false);
    };
    this.placed = () => this.place();
    anchor.setAttribute('aria-haspopup', 'dialog');
    anchor.setAttribute('aria-expanded', 'false');
    document.body.append(this.node);
  }

  get open() {
    return !this.node.hidden;
  }

  // Open it for the session named `name`, with its kept place, the way of listening `mode`
  // and the pause of Auto in seconds.
  show(name, { place, mode, pause }) {
    this.title.textContent = `Talk to ${name}`;
    this.modes.textContent = modesNote(pause);
    this.node.hidden = false;
    this.anchor.setAttribute('aria-expanded', 'true');
    this.listening.choose(mode);
    this.places.choose(place);
    this.place();
    document.addEventListener('pointerdown', this.outside, true);
    window.addEventListener('resize', this.placed);
    this.go.focus({ preventScroll: true });
  }

  // `back` false leaves the focus where the person put it.
  close(back = true) {
    if (!this.open) return;
    this.node.hidden = true;
    this.anchor.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', this.outside, true);
    window.removeEventListener('resize', this.placed);
    if (back) this.anchor.focus({ preventScroll: true });
  }

  // Over the button, starting at its left edge, inside the window.
  place() {
    const box = this.anchor.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = this.node;
    this.node.style.left = `${Math.max(8, Math.min(box.left, innerWidth - width - 8))}px`;
    this.node.style.top = `${Math.max(8, box.top - 8 - height)}px`;
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

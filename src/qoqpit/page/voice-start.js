// Starting a voice conversation and where its figure sits: the popover that the message
// field's talk button opens, “Talk to <session>”, with the figure's place, Docked by the
// message field, Floating where the person moves it, or Full over the window, and Start
// talking; and the place kept for each session in this browser (`qoqpit.voicePlaces`, the 60
// sessions talked to last), the floating figure's spot with it. A narrow window always
// shows the conversation full (voice-orb.js).

export const PLACES = [['docked', 'Docked'], ['floating', 'Floating'], ['full', 'Full']];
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

// The place of `session`'s figure: `{ place, spot }`, where `spot` is the floating figure's
// top left corner as shares of the chat card's width and height, or null where it was not
// moved; Docked where nothing was kept.
export function placeOf(storage, session) {
  const kept = readPlaces(storage)[session] ?? {};
  const place = PLACES.some(([id]) => id === kept.place) ? kept.place : 'docked';
  const { x, y } = kept.spot ?? {};
  const share = (value) => Number.isFinite(value) && value >= 0 && value <= 1;
  return { place, spot: share(x) && share(y) ? { x, y } : null };
}

// Keep `change` ({ place } or { spot }) for `session`, which becomes the one talked to last.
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

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// The popover over the talk button `anchor`: `start(place)` starts the conversation with the
// place chosen. Esc, Cancel and a press beside it close it and leave everything as it was.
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
    const label = element('p', 'voice-start-label', 'Figure');
    label.id = 'voice-start-figure';
    this.choice = element('div', 'segmented voice-start-places');
    this.choice.setAttribute('role', 'radiogroup');
    this.choice.setAttribute('aria-labelledby', label.id);
    this.buttons = PLACES.map(([id, text]) => {
      const button = element('button', '', text);
      button.type = 'button';
      button.dataset.place = id;
      button.setAttribute('role', 'radio');
      button.addEventListener('click', () => this.choose(id));
      return button;
    });
    this.choice.append(...this.buttons);
    this.choice.addEventListener('keydown', (event) => this.arrow(event));
    const note = element('p', 'voice-start-note', 'Kept for this session. A narrow window always uses Full.');
    const cancel = element('button', 'ghost', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => this.close());
    this.go = element('button', 'primary', 'Start talking');
    this.go.type = 'button';
    this.go.addEventListener('click', () => {
      const { chosen } = this;
      this.close(false);
      this.start(chosen);
    });
    const actions = element('div', 'voice-start-actions');
    actions.append(cancel, this.go);
    this.node.append(this.title, label, this.choice, note, actions);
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

  // Open it for the session named `name`, its kept place chosen.
  show(name, place) {
    this.title.textContent = `Talk to ${name}`;
    this.node.hidden = false;
    this.anchor.setAttribute('aria-expanded', 'true');
    this.choose(place);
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

  choose(place) {
    this.chosen = place;
    for (const button of this.buttons) {
      const on = button.dataset.place === place;
      button.setAttribute('aria-checked', String(on));
      button.tabIndex = on ? 0 : -1;
    }
  }

  arrow(event) {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const at = PLACES.findIndex(([id]) => id === this.chosen);
    const next = PLACES[(at + step + PLACES.length) % PLACES.length][0];
    this.choose(next);
    this.buttons.find((button) => button.dataset.place === next).focus();
  }

  // Over the button, starting at its left edge, inside the window.
  place() {
    const box = this.anchor.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = this.node;
    this.node.style.left = `${Math.max(8, Math.min(box.left, innerWidth - width - 8))}px`;
    this.node.style.top = `${Math.max(8, box.top - 8 - height)}px`;
  }
}

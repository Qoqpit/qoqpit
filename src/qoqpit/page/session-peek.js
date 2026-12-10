// A session's peek, as the Ona cockpit's (`kernel.sessions.peek`): the eye among its row's
// actions, or Space on its focused row as Quick Look does, opens a card beside the row (a
// sheet at the bottom on a telephone or a touch screen) with its name, its state and how long
// ago it was active, About (what it is about) and Latest (its latest thread and where it
// stands), and, only while it waits, its Question word for word and highlighted; Open session
// opens it as a click on its row does. One card shows at a time; Esc, a click outside, the eye
// or Space again close it, and the focus goes back to the eye. What the card read last shows
// at once while it is read again, else grey lines; a failure is a quiet line with Retry, and a
// session whose lines are never written says why in a quiet line without it. The functions
// above `Peeks` hold its logic and know nothing of the page.

import { icon } from './icons.js';
import { element, stateLabel } from './session-row.js';

const MINUTE = 60000;
const HOUR = 60 * MINUTE;
const GAP = 6;
const EDGE = 8;
export const SHEET = '(max-width: 600px), (pointer: coarse)';
export const PENDING = 'pending';

// How long ago `at` was, in words: just now, minutes, hours within two days, else days.
export function sinceText(at, now) {
  const time = Date.parse(at);
  if (Number.isNaN(time)) return null;
  const past = Math.max(0, now - time);
  if (past < MINUTE) return 'just now';
  if (past < HOUR) return `${Math.round(past / MINUTE)} min ago`;
  if (past < 48 * HOUR) return `${Math.round(past / HOUR)} h ago`;
  return `${Math.round(past / (24 * HOUR))} d ago`;
}

// The card's line under the name: the state and how long ago the session was active.
export function stateLine(peek, now) {
  return [stateLabel({ state: peek.state }), peek.active ? sinceText(peek.active, now) : null].filter(Boolean).join(' · ');
}

// What the card shows of `peek`, the reading kept or null before the first: About and Latest
// as their text, PENDING (grey lines) while the first reading is under way, or null where
// there is nothing to tell; the question only while the session waits.
export function peekParts(peek, busy) {
  const line = (text) => text ?? (busy && peek === null ? PENDING : null);
  return {
    about: line(peek?.about ?? null),
    thread: line(peek?.thread ?? null),
    question: peek?.state === 'waiting' ? peek.question ?? null : null,
  };
}

// The quiet line of a failure: the reading that failed, else the lines the model could not
// write now; null without either.
export function failureLine(peek, failure) {
  if (failure) return `Could not read it: ${failure}`;
  return peek?.error ? `Could not write it now: ${peek.error}` : null;
}

// The quiet line of a session whose lines are never written, saying why; null for another.
export function unaskedLine(peek) {
  return peek?.unasked ? `No summary: ${peek.unasked}` : null;
}

// Where the card stands beside a row's box, inside the window.
export function besideRow(box, card, room) {
  return {
    left: Math.max(EDGE, Math.min(box.right + GAP, room.width - card.width - EDGE)),
    top: Math.max(EDGE, Math.min(box.top, room.height - card.height - EDGE)),
  };
}

export class Peeks {
  // `container` holds the rows, `find` gives a session by its id, and `choose` opens one
  // whose row cannot be clicked, as one being renamed.
  constructor({ kernel, container, find, choose, describe }) {
    this.kernel = kernel;
    this.container = container;
    this.find = find;
    this.choose = choose;
    this.describe = describe;
    this.readings = new Map();
    this.current = null;
    container.addEventListener('keydown', (event) => this.key(event));
    container.addEventListener('keyup', (event) => this.spaceOnRow(event) && event.preventDefault());
    container.addEventListener('scroll', () => this.current?.place());
  }

  // The eye among the row's actions of `session`, named `name`.
  button(session, name) {
    const label = `Peek at "${name}"`;
    const button = element('button', 'icon peek');
    button.type = 'button';
    button.title = label;
    button.setAttribute('aria-label', label);
    button.setAttribute('aria-haspopup', 'dialog');
    button.setAttribute('aria-expanded', String(this.current?.id === session.id));
    button.append(icon('eye'));
    button.addEventListener('click', () => this.toggle(session));
    return button;
  }

  // Whether `event` is plain Space on a session's row, which peeks instead of opening it.
  spaceOnRow(event) {
    if (event.code !== 'Space' || event.altKey || event.ctrlKey || event.metaKey) return false;
    const id = event.target.closest?.('button.row-main')?.closest('.row')?.dataset.id;
    const session = id === undefined ? null : this.find(id);
    return session !== null && !session.plain;
  }

  key(event) {
    if (!this.spaceOnRow(event)) return;
    event.preventDefault();
    if (!event.repeat) this.toggle(this.find(event.target.closest('.row').dataset.id));
  }

  eye(id) {
    return this.container.querySelector(`.row[data-id="${CSS.escape(id)}"] .peek`);
  }

  toggle(session) {
    const same = this.current?.id === session.id;
    this.current?.close(same);
    if (!same) this.open(session);
  }

  open(session) {
    const { id } = session;
    const card = element('div', 'peek-card');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-labelledby', 'peek-title');
    card.tabIndex = -1;
    const title = element('h2', 'peek-title', session.name);
    title.id = 'peek-title';
    const state = element('p', 'peek-state');
    const body = element('div', 'peek-body');
    const go = element('button', 'small primary', 'Open session');
    go.type = 'button';
    const foot = element('div', 'peek-foot');
    foot.append(go);
    card.append(title, state, body, foot);
    const outside = (event) => {
      if (!card.contains(event.target) && !event.target.closest?.('.peek')) close(false);
    };
    const place = () => this.place(card, id, close);
    const close = (refocus = true) => {
      card.remove();
      this.current = null;
      document.removeEventListener('pointerdown', outside, true);
      window.removeEventListener('resize', place);
      if (refocus) this.eye(id)?.focus();
      this.eye(id)?.setAttribute('aria-expanded', 'false');
    };
    go.addEventListener('click', () => {
      close(false);
      this.openSession(id);
    });
    card.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' && !(event.code === 'Space' && event.target === card)) return;
      event.preventDefault();
      event.stopPropagation();
      close();
    });
    this.current = { id, card, close, place, parts: { title, state, body } };
    document.body.append(card);
    this.eye(id)?.setAttribute('aria-expanded', 'true');
    document.addEventListener('pointerdown', outside, true);
    window.addEventListener('resize', place);
    this.read(session, card);
    card.focus({ preventScroll: true });
  }

  // Open the session as a click on its row does, or choose it where its row is not a button.
  openSession(id) {
    const main = this.container.querySelector(`.row[data-id="${CSS.escape(id)}"] button.row-main`);
    if (main) main.click();
    else this.choose(id);
  }

  place(card, id, close) {
    const row = this.container.querySelector(`.row[data-id="${CSS.escape(id)}"]`);
    const box = row?.getBoundingClientRect();
    if (!box || box.width === 0) {
      close(false);
      return;
    }
    const sheet = matchMedia(SHEET).matches;
    card.classList.toggle('sheet', sheet);
    const at = sheet ? null : besideRow(box, { width: card.offsetWidth, height: card.offsetHeight }, { width: innerWidth, height: innerHeight });
    card.style.left = at ? `${at.left}px` : '';
    card.style.top = at ? `${at.top}px` : '';
  }

  async read(session, card) {
    const shown = () => this.current?.card === card;
    this.draw(session, this.readings.get(session.id) ?? null, true, null);
    try {
      const peek = await this.kernel.call('kernel.sessions.peek', { id: session.id });
      this.readings.set(session.id, peek);
      if (shown()) this.draw(session, peek, false, null);
    } catch (error) {
      if (shown()) this.draw(session, this.readings.get(session.id) ?? null, false, this.describe(error));
    }
  }

  draw(session, peek, busy, failure) {
    const { card, parts, place } = this.current;
    const shown = peek ?? { name: session.name, state: session.state, active: session.active };
    const told = peekParts(peek, busy);
    card.setAttribute('aria-busy', String(busy));
    parts.title.textContent = shown.name;
    parts.state.textContent = stateLine(shown, Date.now());
    parts.state.dataset.state = shown.state;
    const sections = [part('About', told.about), part('Latest', told.thread)];
    if (told.question) {
      const question = element('p', 'peek-question', told.question);
      sections.push(section('Question', question));
    }
    const said = failureLine(peek, failure);
    const why = unaskedLine(peek);
    if (said) {
      const line = element('p', 'peek-failure', `${said} `);
      const retry = element('button', 'link', 'Retry');
      retry.type = 'button';
      retry.addEventListener('click', () => {
        card.focus();
        this.read(session, card);
      });
      line.append(retry);
      sections.push(line);
    } else if (why) {
      sections.push(element('p', 'peek-failure', why));
    }
    parts.body.replaceChildren(...sections.filter(Boolean));
    place();
  }
}

function section(label, content) {
  const node = element('section', 'peek-part');
  node.append(element('h3', '', label), content);
  return node;
}

function part(label, text) {
  if (text === null) return null;
  if (text !== PENDING) return section(label, element('p', '', text));
  const lines = element('div', 'peek-pending');
  lines.setAttribute('aria-hidden', 'true');
  lines.append(element('span', ''), element('span', ''));
  return section(label, lines);
}

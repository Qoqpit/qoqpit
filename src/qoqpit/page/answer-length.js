// The length of the answers a session's typed messages ask for, as the Ona cockpit offers
// it: the icon in the message field's row, tinted while it asks for a length, its name in the
// tooltip, with its menu (Use default, Regular, Medium, Short and Very short, each with its
// size) and the mark under a message sent with a length. The choice is the session's, kept by the kernel (`kernel.sessions.setAnswerLength`)
// and shown alike on every page; a session without one follows the default of the settings.
// The kernel gives the agent the length's note after the words, and leaves it out of the
// conversation; the page only says which length to ask for.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { Menu } from './menu.js';

export const LENGTH_SETTING = 'kernel.sessions.answerLength';
export const LENGTHS = [
  { id: 'regular', label: 'Regular', about: 'As long as the agent finds useful', limit: null, icon: 'length-regular' },
  { id: 'medium', label: 'Medium', about: 'Up to 1,500 characters', limit: 1500, icon: 'length-medium' },
  { id: 'short', label: 'Short', about: 'Up to 800 characters', limit: 800, icon: 'length-short' },
  { id: 'veryShort', label: 'Very short', about: 'Up to 500 characters', limit: 500, icon: 'length-very-short' },
];
export const LENGTH_APPLIES = 'For this session, in every window. Voice conversations have their own length.';

export const lengthOf = (id) => LENGTHS.find((length) => length.id === id) ?? null;

// The length a session's messages ask for: its own, else the default.
export function sessionLength(session, fallback) {
  return lengthOf(session?.answerLength) ?? lengthOf(fallback) ?? LENGTHS[0];
}

// What a length says in words, as its tooltip and to a screen reader.
export function lengthWords(length) {
  const limit = length.limit === null ? '' : `, up to ${length.limit.toLocaleString('en')} characters`;
  return `Answer length: ${length.label}${limit}`;
}

// The quiet mark in the foot of a message sent asking for a length; null for none.
export function lengthMark(event) {
  const length = lengthOf(event.answerLength);
  if (length === null || length.limit === null) return null;
  const mark = element('span', 'msg-length');
  const said = `Sent asking for a ${length.label.toLowerCase()} answer, up to ${length.limit.toLocaleString('en')} characters`;
  mark.title = said;
  mark.setAttribute('aria-label', said);
  mark.append(icon('length'), element('span', 'msg-length-label', length.label));
  return mark;
}

export class LengthChip {
  // `settings` is the settings as the kernel told them (settings-store.js), for the default.
  constructor({ kernel, settings = null }) {
    this.kernel = kernel;
    this.settings = settings;
    this.session = null;
    this.held = null;
    this.button = element('button', 'icon compose-length');
    this.button.type = 'button';
    this.button.dataset.length = LENGTHS[0].id;
    this.button.append(icon(LENGTHS[0].icon));
    this.button.setAttribute('aria-haspopup', 'menu');
    this.button.setAttribute('aria-expanded', 'false');
    this.button.addEventListener('click', () => this.open());
    this.menu = new Menu();
    this.menu.node.classList.add('length-menu');
    settings?.onChange((key) => (key === null || key === LENGTH_SETTING) && this.session && this.draw());
  }

  get fallback() {
    return this.settings?.get(LENGTH_SETTING)?.value ?? 'regular';
  }

  // The session's own choice, or the one just made while the kernel has yet to say so.
  own(session) {
    return this.held?.id === session.id ? this.held.length : session.answerLength ?? null;
  }

  length(session) {
    return sessionLength({ answerLength: this.own(session) }, this.fallback);
  }

  show(session, enabled) {
    if (session.id !== this.session?.id) this.menu.close(false);
    this.session = session;
    this.button.disabled = !enabled;
    if (!enabled) this.menu.close(false);
    this.draw();
  }

  draw() {
    const length = this.length(this.session);
    if (this.button.dataset.length !== length.id) this.button.replaceChildren(icon(length.icon));
    this.button.dataset.length = length.id;
    this.button.classList.toggle('on', length.limit !== null);
    this.button.title = lengthWords(length);
    this.button.setAttribute('aria-label', lengthWords(length));
  }

  // What `kernel.sessions.send` gets for the person's `text` to the session `id`.
  message(id, text) {
    const length = this.session?.id === id ? this.length(this.session) : LENGTHS[0];
    return length.limit === null ? { id, text } : { id, text, answerLength: length.id };
  }

  async choose(id, length) {
    this.held = { id, length };
    if (id === this.session?.id) this.draw();
    try {
      await this.kernel.call('kernel.sessions.setAnswerLength', { id, length });
    } catch {
      // The kernel kept the session's length as it was; the chip shows that one again.
    } finally {
      if (this.held?.id === id && this.held.length === length) this.held = null;
      if (id === this.session?.id) this.draw();
    }
  }

  open() {
    const { id } = this.session;
    const own = this.own(this.session);
    const fallback = sessionLength(null, this.fallback);
    // The focus goes back to the chip, so that the keys go on from where the menu was opened.
    const pick = (length) => () => {
      this.button.focus({ preventScroll: true });
      this.choose(id, length);
    };
    const rows = LENGTHS.map(({ id: length, label, about }) => (
      { label, description: about, current: own === length, action: pick(length) }
    ));
    const items = [
      { heading: 'Answer length' },
      { label: 'Use default', description: `${fallback.label}, from Settings`, current: own === null, action: pick(null) },
      ...rows,
      { text: LENGTH_APPLIES },
    ];
    this.menu.show({ anchor: this.button, label: 'Answer length', items, above: true });
  }
}

// The Answers section of Settings → Default sessions: the length sessions without their own
// ask for (`kernel.sessions.answerLength`), the note the agent receives with it, word for
// word as the kernel gives it (`kernel.answerLengths.list`), and where the voice
// conversation's own length is set.
export class LengthSettings {
  // `settings` is the settings window (settings-window.js); `openVoice` shows the Voice page.
  constructor({ kernel, settings, openVoice }) {
    this.kernel = kernel;
    this.settings = settings;
    this.openVoice = openVoice;
    this.options = null;
    this.note = null;
    settings.store.onChange((key) => (key === null || key === LENGTH_SETTING) && this.drawNote());
  }

  nodes() {
    const card = this.settings.settingRows([LENGTH_SETTING]);
    this.note = element('p', 'length-note');
    card.append(
      row('What the agent receives', 'Added after each message you type, never shown in the chat:', this.note),
      row('Voice conversations', 'Have their own answer length, in Voice.', textButton('Open Voice', this.openVoice)),
    );
    this.drawNote();
    if (this.options === null) {
      this.kernel.call('kernel.answerLengths.list').then(({ options }) => {
        this.options = options;
        this.drawNote();
      }, () => {});
    }
    return [element('h4', 'set-section', 'Answers'), card];
  }

  drawNote() {
    if (this.note === null) return;
    const chosen = this.settings.store.get(LENGTH_SETTING)?.value ?? 'regular';
    const option = this.options?.find((each) => each.id === chosen);
    this.note.classList.toggle('none', !option?.note);
    this.note.textContent = option === undefined
      ? 'Loading…'
      : option.note ?? 'Nothing: the agent answers at the length it finds useful.';
  }
}

function row(label, about, content) {
  const node = element('div', 'set-row');
  const text = element('div', 'set-text');
  text.append(element('span', 'set-label', label), element('p', '', about));
  node.append(text, content);
  return node;
}

function textButton(label, action) {
  const button = element('button', 'small', label);
  button.type = 'button';
  button.addEventListener('click', action);
  return button;
}

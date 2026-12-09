// A session's sleep (`sleep` in the session's info, `kernel.sessions.sleep|wake`): Sleep
// among its row's actions, in its row's menu and in the header, which puts it to sleep once
// its current work has ended; while that is pending, a moon after its name in the row, Cancel
// sleep among the row's actions, and "Sleeps after this work" with Cancel sleep in the
// header. A sleeping session shows Zzz in place of its row's state dot and before its name
// in the header, Wake among its row's actions, and in place of the message box who put it
// to sleep, what happens to messages and one Wake, which starts its agent again in its own
// conversation. Why a session cannot sleep is the kernel's quiet line in its chat
// (`noticeLine` of chat-elements.js). Whether the message box holds an unsent message of the
// person's is told to the kernel (`kernel.sessions.draft`), so that such a session does not
// fall asleep by itself. The functions above `Sleeps` hold its logic and know nothing of the
// page.

import { icon } from './icons.js';

const AWAKE = new Set(['idle', 'working', 'waiting']);
export const PENDING = 'Sleeps after this work';
export const REFUSED_PREFIX = 'notice-sleep-refused-';
const CANNOT = 'This session cannot sleep';

function clock(at) {
  return new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

// What the session's sleep offers: `awake` (Sleep), `pending` (Cancel sleep), `sleeping`
// (Wake, off with why it cannot be resumed now), or null for one that offers none.
export function sleepOf(session) {
  if (!session || session.plain || session.state === 'ended') return null;
  if (session.state === 'sleeping') {
    return { state: 'sleeping', by: session.sleep?.by ?? 'person', refused: session.resumeRefused ?? null };
  }
  if (session.sleep?.state === 'pending') return { state: 'pending', by: session.sleep.by };
  return AWAKE.has(session.state) ? { state: 'awake' } : null;
}

export function idleWords(minutes) {
  if (minutes >= 120 && minutes % 60 === 0) return `${minutes / 60} hours`;
  return `${minutes} minutes`;
}

// The sleeping session's words in place of the message box: who put it to sleep and when,
// and what happens to messages from other sessions.
export function sleepingWords(sleep, time = clock) {
  const at = sleep?.since ? ` at ${time(sleep.since)}` : '';
  if (sleep?.by === 'idle') {
    const idle = sleep.idle ? ` after ${idleWords(sleep.idle)} idle` : '';
    return `Fell asleep by itself${idle}${at}. A message from another session wakes it.`;
  }
  return `Put to sleep by you${at}. Messages from other sessions wait until you wake it.`;
}

// The parts of the kernel's line saying why a session cannot sleep: its lead and the rest.
export function refusedParts(text) {
  return text.startsWith(CANNOT) ? [CANNOT, text.slice(CANNOT.length)] : ['', text];
}

export class Sleeps {
  // `describe` words an error; parts that show a sleep ask to be drawn again with `onChange`.
  constructor({ kernel, describe = (error) => error.message }) {
    this.kernel = kernel;
    this.describe = describe;
    this.listeners = [];
    this.pending = new Set();
    this.errors = new Map();
    this.banner = null;
    this.chatSession = null;
    this.told = new Map();
  }

  onChange(listener) {
    this.listeners.push(listener);
  }

  changed() {
    for (const listener of this.listeners) listener();
    this.showChat(this.chatSession);
  }

  async call(method, id) {
    if (this.pending.has(id)) return;
    this.pending.add(id);
    this.errors.delete(id);
    this.changed();
    try {
      await this.kernel.call(method, { id });
    } catch (error) {
      this.errors.set(id, this.describe(error));
    } finally {
      this.pending.delete(id);
      this.changed();
    }
  }

  sleep(id) {
    return this.call('kernel.sessions.sleep', id);
  }

  wake(id) {
    return this.call('kernel.sessions.wake', id);
  }

  // The row's moon while a sleep is pending, among its facts.
  marks(session) {
    if (sleepOf(session)?.state !== 'pending') return [];
    const mark = element('span', 'sleep-mark');
    mark.title = `${PENDING}: it sleeps once its agent's current work has ended`;
    mark.append(icon('moon'), element('span', 'visually-hidden', PENDING));
    return [mark];
  }

  // The row's Sleep, Cancel sleep or Wake.
  buttons(session, name) {
    const offer = sleepOf(session);
    if (offer === null) return [];
    const [label, glyph, action] = {
      awake: [`Sleep ${name}`, 'moon', () => this.sleep(session.id)],
      pending: [`Cancel sleep of ${name}`, 'moon', () => this.wake(session.id)],
      sleeping: [`Wake ${name}`, 'sun', () => this.wake(session.id)],
    }[offer.state];
    const button = element('button', `icon sleep-button ${offer.state}`);
    button.type = 'button';
    button.append(icon(glyph));
    button.setAttribute('aria-label', label);
    const off = this.pending.has(session.id) || (offer.state === 'sleeping' && offer.refused !== null);
    const why = offer.state === 'sleeping' && offer.refused ? `${label}: not possible, ${offer.refused}` : null;
    button.title = why ?? this.errors.get(session.id) ?? (offer.state === 'awake' ? `${label} once its work ends` : label);
    if (off) button.setAttribute('aria-disabled', 'true');
    button.addEventListener('click', () => off || action());
    return [button];
  }

  // The same action in the row's menu, where a telephone has it.
  menuItems(session) {
    const offer = sleepOf(session);
    if (offer === null || this.pending.has(session.id) || offer.refused) return [];
    const label = { awake: 'Sleep', pending: 'Cancel sleep', sleeping: 'Wake' }[offer.state];
    const action = offer.state === 'awake' ? () => this.sleep(session.id) : () => this.wake(session.id);
    return [{ label, icon: offer.state === 'sleeping' ? 'sun' : 'moon', action }];
  }

  // Zzz before the sleeping session's name in the header.
  drawMark(mark, session) {
    mark.hidden = sleepOf(session)?.state !== 'sleeping';
    mark.title = mark.hidden ? '' : 'Sleeping';
  }

  // The header's Sleep, or while it is pending, its words and Cancel sleep.
  drawControl(control, session) {
    const offer = sleepOf(session);
    const state = offer === null || offer.state === 'sleeping' ? null : offer.state;
    control.hidden = state === null;
    control.dataset.state = state ?? '';
    if (state === null) return control.replaceChildren();
    const { id } = session;
    const error = this.errors.get(id) ?? null;
    if (state === 'awake') {
      const button = element('button', 'icon sleep-now');
      button.type = 'button';
      button.append(icon('moon'));
      button.setAttribute('aria-label', 'Sleep');
      button.title = error ?? 'Sleep: end its agent once its current work has ended, keeping the session';
      button.disabled = this.pending.has(id);
      button.addEventListener('click', () => this.sleep(id));
      return control.replaceChildren(button);
    }
    const words = element('span', 'sleep-pending');
    words.title = error ?? `${PENDING}: it sleeps once its agent's current work has ended`;
    words.append(icon('moon'), element('span', 'sleep-pending-text', PENDING));
    const cancel = element('button', 'small sleep-cancel', 'Cancel sleep');
    cancel.type = 'button';
    cancel.disabled = this.pending.has(id);
    cancel.addEventListener('click', () => this.wake(id));
    return control.replaceChildren(words, cancel);
  }

  // Put the sleeping session's line in place of the chat's message box, once.
  attachChat(chat) {
    this.banner = element('div', 'chat-sleep');
    this.banner.setAttribute('role', 'status');
    this.bannerText = element('span', 'chat-sleep-words');
    this.bannerTitle = element('strong', 'chat-sleep-title', 'This session is sleeping.');
    this.bannerWhy = element('span', 'chat-sleep-why');
    this.bannerText.append(this.bannerTitle, this.bannerWhy);
    this.bannerButton = element('button', 'primary small chat-wake-button', 'Wake');
    this.bannerButton.type = 'button';
    this.bannerButton.addEventListener('click', () => {
      const offer = sleepOf(this.chatSession);
      if (offer?.state === 'sleeping' && offer.refused === null) this.wake(this.chatSession.id);
    });
    const dot = element('span', 'dot');
    dot.dataset.state = 'idle';
    this.banner.append(dot, this.bannerText, this.bannerButton);
    this.banner.hidden = true;
    chat.compose.before(this.banner);
  }

  // Show the chosen session's sleep in its chat.
  showChat(session) {
    this.chatSession = session;
    if (this.banner === null) return;
    const offer = sleepOf(session);
    this.banner.hidden = offer?.state !== 'sleeping';
    if (this.banner.hidden) return;
    const waking = this.pending.has(session.id);
    const error = offer.refused ? `It cannot be woken now: ${offer.refused}.` : this.errors.get(session.id);
    this.bannerWhy.textContent = error ?? sleepingWords(session.sleep);
    this.bannerWhy.classList.toggle('error', Boolean(error));
    this.bannerButton.textContent = waking ? 'Waking…' : 'Wake';
    this.bannerButton.title = 'Start the agent again in this conversation';
    this.bannerButton.disabled = waking || offer.refused !== null;
  }

  // Tell the kernel which sessions this device's message box holds an unsent message for:
  // every one with a draft, its words or its quotes (`quotes`, quote-draft.js), once
  // connected, then each change as the person types or quotes.
  watchDrafts(drafts, device, quotes = null) {
    const tell = (id, draft) => {
      if (this.told.get(id) === draft) return;
      this.told.set(id, draft);
      this.kernel.call('kernel.sessions.draft', { id, device, draft }).catch(() => this.told.delete(id));
    };
    const unsent = (id) => drafts.get(id).trim() !== '' || Boolean(quotes?.has(id));
    drafts.watchers.push((id) => tell(id, unsent(id)));
    quotes?.onChange(({ session }) => tell(session, unsent(session)));
    this.kernel.onReady(() => {
      this.told.clear();
      const ids = [...Object.keys(drafts.stored()), ...drafts.memory.keys(), ...(quotes?.sessions() ?? [])];
      for (const id of new Set(ids)) {
        if (unsent(id)) tell(id, true);
      }
    });
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

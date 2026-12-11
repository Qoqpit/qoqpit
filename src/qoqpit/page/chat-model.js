// The logic of the chat, which knows nothing of the page: a session's conversation as
// read in parts and changed by its events, the blocks it is drawn in, the line naming
// the session's state, drafts kept per session, and the keys of the message box.

import { errorText, stateLabel } from './sidebar.js';

import { INPUT_UNCERTAIN } from './api.js';

export const CHAT_TOPICS = ['kernel.sessions.chat.changed'];
export const PAGE_SIZE = 100;
const DRAFTS = 'qoqpit.drafts';
const STOP_FAILURE = 'Not stopped: ';
const REMOVABLE_INPUT = 'The message may have reached the terminal. Later messages wait for it. ' +
  'Check the conversation and the terminal draft. To continue without waiting for confirmation, ' +
  'clear any leftover draft in the terminal, then use Remove on this message.';

// A session's conversation as far as it was read: its latest events, older ones put in
// front as they are read, and the messages the agent has yet to take. Events are kept
// by id, so that a newer version replaces the one shown, and in the order of their time,
// whatever order they came in.
export class Conversation {
  constructor() {
    this.events = [];
    this.ids = new Map();
    this.waiting = [];
    this.more = false;
    this.loaded = false;
    this.taken = new Set();
  }

  // The latest part, read once the session is shown. Events that came before it are
  // in it: they come over the same connection, ahead of the answer.
  load({ events, more, waiting }) {
    this.events = byTime(events);
    this.more = more;
    this.waiting = [...waiting];
    this.loaded = true;
    this.index();
  }

  // An older part, put in place by time. An event changed since, whose change came before
  // its part was read, keeps the change. Gives the number of events added.
  older({ events, more }) {
    const added = events.filter((event) => !this.ids.has(event.id));
    this.events = byTime([...added, ...this.events]);
    this.more = more;
    this.index();
    return added.length;
  }

  // A change as `kernel.sessions.chat.changed` gives it; whether what is shown changed.
  change({ event, replaces = null, gone = false }) {
    if (!this.loaded) return false;
    if (gone && event.notDeliveredReason) return this.dropEvent(event.id);
    if (gone || event.waiting) return this.changeWaiting(event, gone);
    let shown = false;
    if (replaces !== null) shown = this.dropWaiting(replaces);
    const at = this.ids.get(event.id);
    if (at !== undefined) {
      this.events[at] = event;
      return true;
    }
    const later = this.events.findIndex((other) => Date.parse(other.at) > Date.parse(event.at));
    if (later < 0) {
      this.ids.set(event.id, this.events.length);
      this.events.push(event);
    } else {
      this.events.splice(later, 0, event);
      this.index();
    }
    return true;
  }

  // The events read and the messages waiting, as one line of time: a waiting message stands
  // where it was sent.
  timeline() {
    return byTime([...this.events, ...this.waiting]);
  }

  dropEvent(id) {
    const at = this.ids.get(id);
    if (at === undefined) return false;
    this.events.splice(at, 1);
    this.index();
    return true;
  }

  // A message just sent, as the kernel's answer gives it; shown once, and not again
  // when the agent took it, or it was gone, before the answer came.
  sent(event) {
    return this.change({ event });
  }

  changeWaiting(event, gone) {
    if (gone) return this.dropWaiting(event.id);
    if (this.taken.has(event.id)) return false;
    const at = this.waiting.findIndex((waiting) => waiting.id === event.id);
    if (at < 0) this.waiting.push(event);
    else this.waiting[at] = event;
    return true;
  }

  dropWaiting(id) {
    this.taken.add(id);
    const before = this.waiting.length;
    this.waiting = this.waiting.filter((waiting) => waiting.id !== id);
    return this.waiting.length !== before;
  }

  index() {
    this.ids = new Map(this.events.map((event, at) => [event.id, at]));
  }
}

// Recovery instructions belong to one waiting message, even when another session is shown.
export class InputWarnings {
  constructor() {
    this.items = new Map();
  }

  note(session, event, text, conversation) {
    if (typeof event !== 'string') return false;
    if (!conversation?.loaded || conversation.waiting.some((item) => item.id === event)) {
      this.items.set(event, { session, text });
    }
    return true;
  }

  changed({ event, replaces, gone }) {
    this.items.delete(gone ? event.id : replaces);
  }

  reconcile(session, waiting) {
    const active = new Set(waiting.map((event) => event.id));
    for (const [event, warning] of this.items) {
      if (warning.session === session && !active.has(event)) this.items.delete(event);
    }
  }

  forWaiting(waiting) {
    const event = waiting.find(({ id }) => this.items.has(id));
    return event?.uncertain ? REMOVABLE_INPUT : this.items.get(event?.id)?.text;
  }
}

// The blocks the conversation is drawn in, in the order of its time: every message and notice
// on its own, keyed by its event, a waiting message as such; the agent's words with the tool
// calls that gave it pictures since the event before; the tool calls between two of them as one
// block of steps, keyed by its first; and a day's separator before the first event of a day
// after another's.
export function blocks(events) {
  const drawn = [];
  let day = null;
  for (const block of parts(events)) {
    const [first] = block.events;
    const today = dayOf(first.at);
    if (day !== null && today !== null && today !== day) drawn.push({ key: `day:${first.id}`, kind: 'day', events: [first] });
    if (today !== null) day = today;
    drawn.push(block);
  }
  return drawn;
}

function parts(events) {
  const shown = [];
  let steps = [];
  const close = () => {
    if (steps.length > 0) shown.push({ key: `steps:${steps[0].id}`, kind: 'steps', events: steps });
    steps = [];
  };
  for (const event of events) {
    if (event.kind === 'tool') {
      steps.push(event);
      continue;
    }
    const answer = event.kind === 'message' && event.sender?.kind === 'agent' && !event.waiting;
    const looked = answer ? steps.filter((step) => (step.images ?? []).length > 0) : [];
    close();
    shown.push({ key: event.id, kind: event.waiting ? 'waiting' : event.kind, events: [event, ...looked] });
  }
  close();
  return shown;
}

// Events in the order of their time, those of one time in the order given.
function byTime(events) {
  const time = (event) => {
    const at = Date.parse(event.at);
    return Number.isNaN(at) ? -Infinity : at;
  };
  return [...events].sort((a, b) => time(a) - time(b));
}

function dayOf(at) {
  const time = new Date(at);
  return Number.isNaN(time.getTime()) ? null : time.toDateString();
}

// A day's separator: Today, Yesterday, else its weekday and date, with its year when it is
// not this year's.
export function dayLabel(at, now = new Date()) {
  const day = new Date(at);
  const midnight = (time) => new Date(time.getFullYear(), time.getMonth(), time.getDate()).getTime();
  const ago = Math.round((midnight(now) - midnight(day)) / 86_400_000);
  if (ago === 0) return 'Today';
  if (ago === 1) return 'Yesterday';
  const options = { weekday: 'long', month: 'long', day: 'numeric' };
  if (day.getFullYear() !== now.getFullYear()) options.year = 'numeric';
  return day.toLocaleDateString('en-US', options);
}

// A fork's conversation (forks.py) with the quiet line where its copy began, `fork`
// ({ session, name, at }) as its session gives it: before its first event from the copy
// on, once what comes before is read; `more` says older events are still unread.
export function withCopyLine(events, fork, more) {
  if (!fork) return events;
  const from = Date.parse(fork.at);
  const first = events.findIndex((event) => Date.parse(event.at) >= from);
  const at = first < 0 ? events.length : first;
  if (at === 0 && more) return events;
  return [...events.slice(0, at), copyLine(fork), ...events.slice(at)];
}

const copyLines = new Map();

// The quiet line itself, a kernel notice made once for each fork so that it is drawn once.
function copyLine(fork) {
  const key = `${fork.session} ${fork.at} ${fork.name}`;
  if (!copyLines.has(key)) {
    const time = new Date(fork.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    const text = `Conversation copied from ${fork.name} · ${time}`;
    copyLines.set(key, { id: `copied:${fork.session}`, kind: 'notice', at: fork.at, text, sender: { kind: 'kernel' } });
  }
  return copyLines.get(key);
}

// Who a message is from, as its heading says: nothing for the session's own agent, its side
// chat's summary (side-chat.js) as such, and another session's agent by that session's name.
export function senderLabel(sender, nameOf) {
  if (sender.kind === 'person') return 'You';
  if (sender.sideChat) return 'From the side chat';
  if (sender.kind === 'session') return `From ${nameOf(sender.session) ?? 'another session'}`;
  return null;
}

// The line above the message box: the session's state, what the person can do about
// it, and whether a turn can be stopped or a message sent.
export function stateLine(session, capabilities = {}) {
  const notes = {
    question: 'Answer it in the terminal.',
    permission: 'Allow or refuse it in the terminal.',
    login: 'Sign in in the terminal.',
  };
  let note = session.reason ?? null;
  if (session.state === 'waiting') note ??= notes[session.waitingFor] ?? null;
  if (session.state === 'ended') note = 'It takes no more messages.';
  return {
    state: session.state,
    label: stateLabel(session),
    note,
    canStop: session.state === 'working' || (session.state === 'waiting' &&
      session.waitingFor === 'permission' && capabilities.stopWaitingForPermission === true),
    canSend: session.state !== 'ended',
  };
}

export async function stopSession(kernel, id, errors) {
  try {
    await kernel.call('kernel.sessions.stop', { id });
    if (errors.get(id)?.startsWith(STOP_FAILURE)) errors.delete(id);
  } catch (error) {
    errors.set(id, `${STOP_FAILURE}${errorText(error)}`);
  }
}

// Drafts by session, kept in the browser's storage so that they outlast a reload and
// reach the page's other tabs. A draft storage refuses, when it is off or full, stays in
// the page's memory for as long as the page, ahead of what storage holds. Each of
// `watchers` is told every draft set, with its session.
export class Drafts {
  constructor(storage) {
    this.storage = storage;
    this.memory = new Map();
    this.watchers = [];
  }

  stored() {
    try {
      const drafts = JSON.parse(this.storage.getItem(DRAFTS) ?? '{}');
      return typeof drafts === 'object' && drafts !== null ? drafts : {};
    } catch {
      return {};
    }
  }

  get(session) {
    return this.memory.has(session) ? this.memory.get(session) : this.stored()[session] ?? '';
  }

  set(session, text) {
    const drafts = this.stored();
    if (text === '') delete drafts[session];
    else drafts[session] = text;
    try {
      this.storage.setItem(DRAFTS, JSON.stringify(drafts));
      this.memory.delete(session);
    } catch {
      this.memory.set(session, text);
    }
    for (const watch of this.watchers) watch(session, text);
  }
}

// The draft after a message failed to go: the message, ahead of whatever was typed since.
export function restoredDraft(failed, typed) {
  return typed.trim() === '' ? failed : `${failed}\n\n${typed}`;
}

export const SEND = 'kernel.sessions.send';

export function sendScope(id) {
  return `${SEND}.${id}`;
}

export function applySendFailure(error, { pending, warn, restore }) {
  if (error.code === INPUT_UNCERTAIN) return warn(error.data?.event, error.message) ? null : error.message;
  const reason = error.reason ? `${error.message}: ${error.reason}` : error.message;
  if (pending) return `Send result unavailable: ${reason}`;
  restore();
  return `Not sent: ${reason}`;
}

// What a key pressed in the message box does, by the physical key (`code`), never by
// the character it types; nothing while an input method is composing.
export function chatKey(event, { canStop }) {
  if (event.isComposing || event.keyCode === 229) return null;
  const plain = !event.ctrlKey && !event.metaKey && !event.altKey;
  const enter = event.code === 'Enter' || event.code === 'NumpadEnter' || (event.code === '' && event.key === 'Enter');
  if (enter && plain && !event.shiftKey) return 'send';
  if (event.code === 'Escape' && plain && !event.shiftKey && canStop) return 'stop';
  if (event.code === 'ArrowDown' && event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) return 'newest';
  return null;
}

// Whether a scrolled list shows its end, within `slack` pixels.
export function atEnd({ scrollTop, scrollHeight, clientHeight }, slack = 24) {
  return scrollHeight - scrollTop - clientHeight <= slack;
}

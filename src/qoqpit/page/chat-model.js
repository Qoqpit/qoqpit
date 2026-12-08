// The logic of the chat, which knows nothing of the page: a session's conversation as
// read in parts and changed by its events, the blocks it is drawn in, the line naming
// the session's state, drafts kept per session, and the keys of the message box.

import { errorText, stateLabel } from './sidebar.js';

import { INPUT_UNCERTAIN } from './api.js';

export const CHAT_TOPICS = ['kernel.sessions.chat.changed'];
export const PAGE_SIZE = 100;
const DRAFTS = 'qoqpit.drafts';
const HINT_LENGTH = 80;
const STOP_FAILURE = 'Not stopped: ';
const REMOVABLE_INPUT = 'The message may have reached the terminal. Later messages wait for it. ' +
  'Check the conversation and the terminal draft. To continue without waiting for confirmation, ' +
  'clear any leftover draft in the terminal, then use Remove on this message.';

// A session's conversation as far as it was read: its latest events, older ones put in
// front as they are read, and the messages the agent has yet to take. Events are kept
// by id, so that a newer version replaces the one shown.
export class Conversation {
  constructor() {
    this.events = [];
    this.ids = new Map();
    this.waiting = [];
    this.more = false;
    this.loaded = false;
    this.early = new Map();
    this.taken = new Set();
  }

  // The latest part, read once the session is shown. Events that came before it are
  // in it: they come over the same connection, ahead of the answer.
  load({ events, more, waiting }) {
    this.events = [...events];
    this.more = more;
    this.waiting = [...waiting];
    this.loaded = true;
    this.index();
  }

  // An older part, put in front. An event changed since, whose change came before its
  // part was read, keeps the change. Gives the number of events added.
  older({ events, more }) {
    const added = events.filter((event) => !this.ids.has(event.id)).map((event) => this.early.get(event.id) ?? event);
    for (const event of added) this.early.delete(event.id);
    this.events = [...added, ...this.events];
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
    if (this.more && this.events.length > 0 && Date.parse(event.at) < Date.parse(this.events[0].at)) {
      this.early.set(event.id, event);
      return shown;
    }
    const later = event.notDeliveredReason
      ? this.events.findIndex((other) => Date.parse(other.at) > Date.parse(event.at)) : -1;
    if (later < 0) {
      this.ids.set(event.id, this.events.length);
      this.events.push(event);
    } else {
      this.events.splice(later, 0, event);
      this.index();
    }
    return true;
  }

  dropEvent(id) {
    this.early.delete(id);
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

// The blocks the conversation is drawn in: each message and notice on its own, and each
// run of tool calls next to each other as one, keyed by its first event.
export function blocks(events) {
  const drawn = [];
  for (const event of events) {
    const last = drawn.at(-1);
    if (event.kind === 'tool' && last?.kind === 'tools') last.events.push(event);
    else drawn.push({ key: event.id, kind: event.kind === 'tool' ? 'tools' : event.kind, events: [event] });
  }
  return drawn;
}

// How a tool call is named on its one line: the tool, the first words of its input,
// and how it went.
export function toolLine(event) {
  return { name: event.tool ?? 'Tool', hint: hint(event.text), outcome: outcome(event) };
}

export function outcome(event) {
  if (event.result === null || event.result === undefined) return 'running';
  return event.error ? 'failed' : 'done';
}

function hint(text) {
  let input = text;
  try {
    input = JSON.parse(text);
  } catch {
    // Not JSON: the text itself.
  }
  const words = typeof input === 'object' && input !== null
    ? Object.values(input).find((value) => typeof value === 'string') ?? ''
    : String(input);
  const line = words.replace(/\s+/g, ' ').trim();
  return line.length > HINT_LENGTH ? `${line.slice(0, HINT_LENGTH - 1)}…` : line;
}

// The one line of a run of tool calls: how many, which tools, and how they went.
export function runLine(events) {
  const counts = new Map();
  for (const event of events) counts.set(event.tool ?? 'Tool', (counts.get(event.tool ?? 'Tool') ?? 0) + 1);
  const tools = [...counts].map(([name, count]) => (count > 1 ? `${name} ×${count}` : name)).join(', ');
  const outcomes = events.map(outcome);
  const failed = outcomes.filter((o) => o === 'failed').length;
  let state = 'done';
  if (outcomes.includes('running')) state = 'running';
  else if (failed > 0) state = 'failed';
  return { count: `${events.length} tool calls`, tools, outcome: state, failed };
}

export const OUTCOMES = { running: 'Running', done: 'Done', failed: 'Failed' };

// Who a message is from, as its heading says: nothing for the session's own agent, and
// another session's agent by that session's name.
export function senderLabel(sender, nameOf) {
  if (sender.kind === 'person') return 'You';
  if (sender.kind === 'session') return `From ${nameOf(sender.session) ?? 'another session'}`;
  return null;
}

// The line above the message box: the session's state, what the person can do about
// it, and whether a turn can be stopped or a message sent.
export function stateLine(session, capabilities = {}) {
  const notes = {
    question: 'Answer it in the terminal.',
    permission: 'Allow or refuse it in the terminal.',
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

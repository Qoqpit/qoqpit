// When a session starts waiting for the person, as this device's notifications tell it
// (notices.js): a question or a permission while the kernel says it waits for one, and a
// long turn when a turn of at least LONG_TURN ends with the agent idle. Each wait has a key
// of its own, so that it is told once, and it ends when the session no longer waits for it.
// The rules know nothing of the browser.

export const LONG_TURN = 5 * 60 * 1000;
export const REASONS = [
  { id: 'question', label: 'A session asks a question' },
  { id: 'permission', label: 'A session asks for permission' },
  { id: 'finished', label: 'A long turn finishes', about: 'Turns longer than 5 minutes.' },
];
const CHOICE_KEY = 'qoqpit.notifications';
const TOLD_KEY = 'qoqpit.notificationsTold';
const TOLD_KEPT = 50;
export const OFF = { on: false, question: true, permission: true, finished: false };
const BODIES = {
  question: 'A question is waiting for you.',
  permission: 'A permission is waiting for you.',
  finished: 'Finished a long turn.',
};

// This device's choice: whether it notifies, and of what.
export function readChoice(storage) {
  try {
    const kept = JSON.parse(storage.getItem(CHOICE_KEY) ?? '{}');
    const choice = { ...OFF };
    for (const key of Object.keys(OFF)) if (typeof kept?.[key] === 'boolean') choice[key] = kept[key];
    return choice;
  } catch {
    return { ...OFF };
  }
}

export function keepChoice(storage, choice) {
  storage.setItem(CHOICE_KEY, JSON.stringify(choice));
}

// Whether the wait `key` was told on this device already, and if not, mark it told: each
// page of the device that sees the wait asks, and only the first tells it.
export function firstTelling(storage, key) {
  let told = [];
  try {
    told = JSON.parse(storage.getItem(TOLD_KEY) ?? '[]');
  } catch {
    told = [];
  }
  if (!Array.isArray(told)) told = [];
  if (told.includes(key)) return false;
  storage.setItem(TOLD_KEY, JSON.stringify([...told, key].slice(-TOLD_KEPT)));
  return true;
}

// The words of a notification: the session's name and the kind of its wait, nothing of the
// conversation.
export function noticeWords(name, kind) {
  return { title: name, body: BODIES[kind] };
}

const moment = (text) => Date.parse(text);

// The sessions' waits as they change: `observe` takes the whole list each time it changes
// and gives back the waits that began and those that ended. The first list it sees only
// sets where each session stands, so a wait that began before the page knew is not told.
export class Waits {
  constructor() {
    this.seen = null;
  }

  observe(sessions) {
    const before = this.seen;
    const now = new Map();
    const started = [];
    const ended = [];
    for (const session of sessions) {
      const earlier = before?.get(session.id) ?? null;
      const stand = standing(session, earlier);
      now.set(session.id, stand);
      if (before === null) continue;
      if (stand.wait !== null && stand.wait.key !== earlier?.wait?.key) started.push({ id: session.id, name: session.name, ...stand.wait });
      if (earlier?.wait && earlier.wait.key !== stand.wait?.key) ended.push({ id: session.id, ...earlier.wait });
    }
    for (const [id, earlier] of before ?? []) {
      if (!now.has(id) && earlier.wait) ended.push({ id, ...earlier.wait });
    }
    this.seen = now;
    return { started, ended };
  }
}

// Where a session stands: its state, when its turn began while it has one, and its wait.
// A turn lasts while the agent works and while it waits for the person in between.
function standing(session, earlier) {
  const { state } = session;
  let turn = null;
  if (state === 'working') turn = earlier?.turn ?? moment(session.since);
  else if (state === 'waiting') turn = earlier?.turn ?? null;
  let wait = null;
  if (state === 'waiting' && session.waitingFor) {
    wait = { kind: session.waitingFor, key: `${session.id}:${session.waitingFor}:${session.since}` };
  } else if (state === 'idle' && earlier?.wait?.kind === 'finished') {
    wait = earlier.wait;
  } else if (state === 'idle' && earlier?.turn != null && moment(session.since) - earlier.turn >= LONG_TURN) {
    wait = { kind: 'finished', key: `${session.id}:finished:${session.since}` };
  }
  return { state, turn, wait };
}

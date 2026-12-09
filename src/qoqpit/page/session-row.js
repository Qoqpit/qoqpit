// A session's row in the sidebar, one line: the dot of its state, its mark (session-mark.js),
// its name, and at the end a pill saying what it waits for or that it works, or else how
// long ago it last changed. Its other facts are there for a screen reader only, and its
// actions (sidebar.js) take the place of the end on hover, focus and the chosen row. The
// functions above `rowLine` hold its logic and know nothing of the page.

import { modelName } from './model-name.js';
import { markFacts, markOf, sessionMark } from './session-mark.js';

const STATES = {
  starting: 'Starting',
  working: 'Working',
  idle: 'Idle',
  waiting: 'Waiting for you',
  interrupted: 'Interrupted',
  unknown: 'Unknown',
  sleeping: 'Sleeping',
  ended: 'Ended',
};
const WAITING_FOR = {
  question: 'Waiting for an answer',
  permission: 'Waiting for permission',
  login: 'Not signed in',
};
// The verb of a waiting session's pill: what the person is asked to do.
const ASKED = { question: 'Answer', permission: 'Approve', login: 'Sign in' };
const MINUTE = 60000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

export function stateLabel(session) {
  if (session.state === 'waiting' && session.waitingFor in WAITING_FOR) {
    return WAITING_FOR[session.waitingFor];
  }
  return STATES[session.state] ?? session.state;
}

// The pill at the end of a row: a waiting session's verb, or Working; null for the rest,
// whose row shows its time.
export function pillOf(session) {
  if (session.state === 'waiting') return { tone: 'waiting', label: ASKED[session.waitingFor] ?? 'Waiting' };
  if (session.state === 'working') return { tone: 'working', label: 'Working' };
  return null;
}

// How long ago `at` was, as short as a row's end has room for: now, minutes, hours, the
// day of the week within a week, else the date.
export function ago(at, now) {
  const time = Date.parse(at);
  if (Number.isNaN(time)) return '';
  const past = Math.max(0, now - time);
  if (past < MINUTE) return 'now';
  if (past < HOUR) return `${Math.floor(past / MINUTE)}m`;
  if (past < DAY) return `${Math.floor(past / HOUR)}h`;
  const options = past < 7 * DAY ? { weekday: 'short' } : { month: 'short', day: 'numeric' };
  return new Date(time).toLocaleDateString('en-US', options);
}

// What a row shows: its mark, the session's name, whether Qoqpit took it from the
// conversation, its harness and place by their names when the kernel gave them, its state
// and pill, when it last changed, and the model of its newest reply, or the one asked for
// before the first, as a person says it.
export function describe(session, names) {
  return {
    mark: markOf(session, names),
    name: session.name,
    fromConversation: session.namedBy === 'conversation',
    harness: names.harnesses.get(session.harness) ?? session.harness,
    place: names.places.get(session.place) ?? session.place,
    state: session.state,
    stateLabel: stateLabel(session),
    pill: pillOf(session),
    at: session.active ?? null,
    reason: session.reason ?? null,
    model: modelName(session.answered ?? session.model),
    warning: session.warning ?? null,
    ended: session.state === 'ended',
  };
}

export const FROM_CONVERSATION = 'Named from the conversation';

// The row's tooltip: its state with the reason, the warning of a model that answered in
// place of the one asked for, and a name taken from the conversation.
export function rowTitle(shown) {
  const state = shown.reason ? `${shown.stateLabel}: ${shown.reason}` : shown.stateLabel;
  const lines = [state, shown.warning, shown.fromConversation ? FROM_CONVERSATION : null];
  return lines.filter((line) => line).join('\n');
}

// Fill a row's main control: the dot of `shown.state` (a plain terminal has none), the mark,
// `name` (the name or the field it is renamed in), quiet `marks` such as a wake's
// (session-wake.js), the pill or the time, and for a screen reader the facts `first`, the
// mark's words and the facts `rest`.
export function rowLine(main, shown, name, { first = [], rest = [], marks = [] }) {
  if (shown.state) {
    const dot = element('span', 'dot');
    dot.dataset.state = shown.state;
    main.append(dot);
  }
  main.append(sessionMark(shown.mark), name, ...marks);
  if (shown.pill) {
    const pill = element('span', `pill ${shown.pill.tone}`, shown.pill.label);
    pill.setAttribute('aria-hidden', 'true');
    main.append(pill);
  } else if (shown.at) {
    const time = element('span', 'row-meta', ago(shown.at, Date.now()));
    time.dataset.at = shown.at;
    main.append(time);
  }
  const box = element('span', 'row-facts visually-hidden');
  box.append(...first, ...markFacts(shown.mark), ...rest);
  main.append(box);
}

// The facts of an agent's session for a screen reader: its state, then its mark's words,
// its place and its model.
export function sessionFacts(shown) {
  const state = element('span', 'state', shown.stateLabel);
  state.dataset.state = shown.state;
  const facts = [element('span', 'place', shown.place)];
  if (shown.model !== null) {
    const model = element('span', 'model', shown.model);
    model.classList.toggle('warning', shown.warning !== null);
    facts.push(model);
  }
  return { first: [state], rest: facts };
}

// The times at the rows' ends in `root`, told again as the minutes pass.
export function refreshTimes(root, now = Date.now()) {
  for (const time of root.querySelectorAll('.row-meta[data-at]')) time.textContent = ago(time.dataset.at, now);
}

export function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

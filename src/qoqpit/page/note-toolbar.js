// The parts of a note's bar, beside the chat (notes.js) and on the note's own page
// (note-page.js), in the cockpit's order: one line of 44 pixels with the note's title, the
// marks of the sessions that hold it and the plus that attaches it to another, then its tools
// as icon buttons; under it who changed it last and when; and the banner that says who
// changed the note while it was read, with Hide marks. Read aloud (note-reading.js) has its
// place before Edit. On a telephone History and PDF step into More, so that the title keeps
// its room.

import { icon } from './icons.js';
import { writerName } from './note-list-model.js';
import { markOf, markWords, sessionMark } from './session-mark.js';

const MOST_MARKS = 3;
// A telephone, where the note takes the whole card in place of the chat.
export const PHONE = '(max-width: 600px)';

export function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// An icon button of the bar, named in its tooltip and to a screen reader.
export function toolButton(name, label, action) {
  const control = element('button', 'icon note-bar-tool');
  control.type = 'button';
  control.append(icon(name));
  control.setAttribute('aria-label', label);
  control.title = label;
  control.addEventListener('click', () => action(control));
  return control;
}

// How long ago, in words: just now, minutes, then today's or yesterday's time, then the date.
export function agoWords(iso, now = Date.now()) {
  const at = new Date(iso);
  const minutes = Math.floor((now - at.getTime()) / 60000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? '' : 's'} ago`;
  const time = at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const day = new Date(now);
  if (at.toDateString() === day.toDateString()) return `Today ${time}`;
  day.setDate(day.getDate() - 1);
  if (at.toDateString() === day.toDateString()) return `Yesterday ${time}`;
  return at.toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

// Who wrote a note or one of its versions, as the bar names them at the start of a line.
export function writerWords(entry, nameOf) {
  if (entry.person) return 'You';
  return entry.writer === null ? 'Another client' : nameOf(entry.writer) ?? 'A removed session';
}

// The mark of who wrote it: the person's icon or the session's mark; null for another
// client. `sessions` has get(id) and names(), as the sidebar knows them.
export function writerMark(entry, sessions) {
  if (entry.person) return icon('user');
  if (entry.writer === null) return null;
  const mark = markOf(sessions.get(entry.writer) ?? { harness: '' }, sessions.names());
  const node = sessionMark(mark);
  node.title = markWords(mark).join('\n');
  return node;
}

// The line under the bar: who changed the note last and when; its version and the full
// time in the tooltip.
export function drawAbout(line, note, sessions) {
  const nameOf = (id) => sessions.get(id)?.name ?? null;
  const who = writerWords(note, nameOf);
  const mark = writerMark(note, sessions);
  const at = note.written ?? note.updated;
  line.replaceChildren('Changed by ', ...(mark ? [mark] : []), `${who} · ${agoWords(at)}`);
  line.title = `Version ${note.version} · written by ${writerName(note, nameOf)} · ${new Date(at).toLocaleString()}`;
}

// The rows that History and PDF of the bar add at the top of More on a telephone, where
// their buttons step aside; none while they wait. History opens its popover under `anchor`.
export function phoneTools({ history, pdf, anchor }) {
  if (!matchMedia(PHONE).matches) return [];
  const rows = [];
  if (!history.button.disabled) rows.push({ label: 'History', icon: 'history', action: () => history.list(anchor) });
  if (!pdf.disabled) rows.push({ label: 'Save as PDF', icon: 'pdf', action: () => pdf.click() });
  return rows.length ? [...rows, { line: true }] : [];
}

// The History and PDF buttons, which on a telephone step into More.
export function wideOnly(...controls) {
  for (const control of controls) control.classList.add('note-wide-tool');
}

// The marks of the sessions that hold the note, at most three and the number of the rest;
// `holderMark(id)` draws one.
export function drawHolders(box, note, sessions, holderMark) {
  const names = note.holders.slice(MOST_MARKS).map((id) => sessions.get(id)?.name ?? 'a removed session');
  const parts = note.holders.slice(0, MOST_MARKS).map(holderMark);
  if (names.length) {
    const more = element('span', 'holders-more', `+${names.length}`);
    more.title = names.join(', ');
    more.setAttribute('aria-label', `and ${names.length} more: ${names.join(', ')}`);
    parts.push(more);
  }
  if (!parts.length) parts.push(element('span', 'holders-none', 'No session holds this note'));
  box.replaceChildren(...parts);
}

// The banner under the bar while the note shows what changed: who changed it, while it was
// read or since it was last open, and Hide marks, which shows it without them.
export class ChangeBanner {
  constructor(hide) {
    this.node = element('div', 'note-banner');
    this.node.setAttribute('role', 'status');
    this.node.hidden = true;
    this.text = element('p', 'note-banner-text');
    const button = element('button', 'note-banner-hide', 'Hide marks');
    button.type = 'button';
    button.addEventListener('click', () => hide());
    this.node.append(icon('refresh'), this.text, button);
  }

  // Say who changed the note shown with its marks, or hide the banner for null; the
  // person's own change is told without when.
  show(note, nameOf, whileRead) {
    this.node.hidden = note === null;
    if (note === null) return;
    const when = note.person ? '' : whileRead ? ' while you read it' : ' since you last had it open';
    this.text.textContent = `${writerWords(note, nameOf)} changed this note${when}. Changes are marked.`;
  }
}

// The mark of a session that holds a note, named in its tooltip and for a screen reader.
// `sessions` has get(id) and names(), as the sidebar knows them.
export function holderMark(id, sessions) {
  const session = sessions.get(id);
  const name = session === null ? 'A removed session' : session.name;
  const ended = session?.state === 'ended';
  const mark = markOf(session ?? { harness: '' }, sessions.names());
  const node = sessionMark(mark);
  node.title = [ended ? `${name} (ended)` : name, ...(session ? markWords(mark) : [])].join('\n');
  const holder = element('span', 'holder');
  holder.classList.toggle('ended', ended || session === null);
  holder.setAttribute('role', 'img');
  holder.setAttribute('aria-label', ended ? `${name}, ended` : name);
  holder.append(node);
  return holder;
}

// The sessions that hold the note and still run an agent, which it can open beside.
export function liveHolders(note, sessions) {
  return note.holders.map((id) => sessions.get(id)).filter((session) => session !== null && session.state !== 'ended');
}

// The menu's rows of the sessions the note can be attached to: those that run an agent and
// do not hold it; `attach(id)` attaches it to one.
export function attachItems(note, sessions, attach) {
  const free = sessions.all().filter((session) => session.state !== 'ended' && !note.holders.includes(session.id));
  if (free.length === 0) return [{ text: 'Every session holds this note' }];
  return free.map((session) => ({ label: session.name, mark: holderMark(session.id, sessions), action: () => attach(session.id) }));
}

// What the note's place shows while the session holds no note: what a note is for, with
// Attach a note and New note.
export function noteEmpty({ attach, create }) {
  const box = element('div', 'note-empty');
  const attachButton = element('button', '', 'Attach a note');
  const createButton = element('button', 'primary', 'New note');
  for (const [control, action] of [[attachButton, attach], [createButton, create]]) {
    control.type = 'button';
    control.addEventListener('click', () => action());
  }
  const actions = element('div', 'note-empty-actions');
  actions.append(attachButton, createButton);
  box.append(
    icon('notes'),
    element('h2', 'note-empty-title', 'No note for this session'),
    element('p', 'note-empty-text', 'A note keeps what you and the agents agree on. The agent can read it and write to it.'),
    actions,
  );
  return box;
}

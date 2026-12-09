// What the kernel told a session's agent about a note (the kernel's note_notices.py): that
// a note it holds changed, or that the person attached, detached or started one for it,
// drawn as a quiet line in the chat with the note's title and who did it, never as the
// person's words. Its parts are read from the words the agent was given.

import { icon } from './icons.js';

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clock(at) {
  return new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

const TOLD = /^\[(The person|Another client|Session "(.*?)") (changed|started|attached|detached|restored version (\d+) of) the note "(.*)" \([a-z0-9-]+\)(?:; it is at version (\d+))?/;

// A message of the kernel's whose words are a notice about a note; its id is the agent's own
// once the agent took it, so the words tell it.
export function isNoteNotice(event) {
  return event.sender.kind === 'kernel' && !event.sender.wake && TOLD.test(event.text);
}

// The parts of the notice: who did it (`null` for the person), what was done, the note's
// title and its version; `null` for words this page does not know.
export function noteNotice(text) {
  const found = TOLD.exec(text);
  if (found === null) return null;
  const [, by, session, done, restored, title, version] = found;
  const who = by === 'The person' ? null : session ?? by;
  const action = restored === undefined ? done : 'restored';
  return { who, action, title, version: version === undefined ? null : Number(version), restored: restored === undefined ? null : Number(restored) };
}

// The line's words as [text, strong] pairs, so that the names stand out; the person is "You".
export function noticeWords({ who, action, title, version, restored }) {
  const actor = who === null ? ['You', false] : [who, who !== 'Another client'];
  const [done, after] = {
    changed: ['updated', ` to version ${version}.`],
    restored: [`restored version ${restored} of`, ` as version ${version}.`],
    started: ['started', ' for this session.'],
    attached: ['attached', '. The agent can read it and write to it.'],
    detached: ['detached', '. The agent no longer has it.'],
  }[action];
  return [actor, [` ${done} `, false], [title, true], [after, false]];
}

export function noteLine(event, waiting) {
  const line = element('p', 'chat-notice chat-note');
  line.dataset.id = event.id;
  const parts = noteNotice(event.text);
  const text = element('span', 'chat-note-text');
  if (parts === null) text.textContent = event.text;
  else for (const [words, strong] of noticeWords(parts)) text.append(strong ? element('strong', '', words) : words);
  const time = element('time', 'chat-note-time', clock(event.at));
  time.dateTime = event.at;
  const holding = parts !== null && (parts.action === 'attached' || parts.action === 'detached');
  line.title = `What the agent was told${waiting ? ', waiting for the agent' : ''}:\n${event.text}`;
  line.append(icon(holding ? 'paperclip' : 'file'), text, time);
  line.classList.toggle('waiting', waiting);
  return line;
}

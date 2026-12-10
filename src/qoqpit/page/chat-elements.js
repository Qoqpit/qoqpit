// The elements shared by the chat's steps, separators, notices and controls.

import { icon } from './icons.js';
import { isNoteNotice, noteLine } from './note-notice.js';
import { REFUSED_PREFIX, refusedParts } from './session-sleep.js';
import { SWITCHED_PREFIX } from './session-switch.js';
import { wakeText } from './session-wake.js';

export function toolDetail(event) {
  const parts = [element('pre', 'tool-input', event.text)];
  if (event.result !== null && event.result !== undefined) {
    parts.push(element('pre', `tool-result${event.error ? ' failed' : ''}`, event.result));
  }
  return parts;
}

// A line opened on demand; what it holds is drawn when it is first opened, and stays
// open while the conversation changes around it, as `open` keeps its key.
export function foldable(open, className, key, content) {
  const root = element('details', className);
  const summary = element('summary', 'fold-line');
  const inside = element('div', 'fold-content');
  root.append(summary, inside);
  const fill = () => inside.childElementCount === 0 && inside.append(...content());
  root.addEventListener('toggle', () => {
    if (root.open) {
      open.add(key);
      fill();
    } else {
      open.delete(key);
    }
  });
  if (open.has(key)) {
    root.open = true;
    fill();
  }
  return { root, summary, dataset: root.dataset };
}

export function stopButton(onClick) {
  const button = element('button', 'chat-stop', 'Stop');
  button.type = 'button';
  button.prepend(icon('stop'));
  button.addEventListener('click', onClick);
  return button;
}


export function messageResult(event) {
  return event.result == null ? [] : [element('p', `msg-result${event.error ? ' failed' : ''}`, event.result)];
}

// When a message or a line was written: its hour, after its date when it is not today's
// (`Dec 7 · 17:24`), with the year when it is not this year's.
export function clock(at, now = new Date()) {
  const date = new Date(at);
  const hour = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  if (date.toDateString() === now.toDateString()) return hour;
  const day = { day: 'numeric', month: 'short' };
  if (date.getFullYear() !== now.getFullYear()) day.year = 'numeric';
  return `${date.toLocaleDateString([], day)} · ${hour}`;
}

const COMPACTION_PREFIX = 'notice-compaction-';

// A compaction's notice, `Compacted automatically · context 82% → 21% · took 14s`, as a
// separator with the time it ended after its lead and the rest smaller, each part kept whole
// on its line.
export function compactedLine(event) {
  const [lead, ...rest] = event.text.split(' · ');
  const line = separator('chat-notice chat-compacted', `${lead} at ${clock(event.at)}`, 'p');
  if (rest.length === 0) return line;
  const sub = element('span', 'chat-sep-sub');
  rest.forEach((part, index) => sub.append(index > 0 ? ' ' : '', element('span', '', `· ${part}`)));
  line.firstChild.append(' ', sub);
  return line;
}

export function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// A centred quiet line between two hairlines: a kernel notice, a day, how long a turn took.
export function separator(className, text, tag = 'div') {
  const line = element(tag, `chat-sep ${className}`);
  line.append(element('span', 'chat-sep-text', text));
  return line;
}

export function iconButton(name, label, onClick) {
  const button = element('button', 'icon');
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.append(icon(name));
  button.addEventListener('click', onClick);
  return button;
}

function showAction(parent, button, visible) {
  if (visible && button.parentNode === null) parent.append(button);
  if (!visible) button.remove();
}

export function sendAlert(onRetry, onDismiss) {
  const root = element('p', 'chat-unsent');
  const text = element('span', 'chat-unsent-text');
  text.setAttribute('role', 'alert');
  const retry = element('button', 'chat-retry', 'Retry send');
  const dismiss = element('button', 'chat-retry', 'Dismiss retry');
  retry.type = dismiss.type = 'button';
  retry.addEventListener('click', onRetry);
  dismiss.addEventListener('click', onDismiss);
  root.append(text);
  const show = (message, canRetry, canDismiss) => {
    root.hidden = message === null;
    text.textContent = message ?? '';
    showAction(root, retry, canRetry);
    showAction(root, dismiss, canDismiss);
  };
  return { root, show };
}

// A wake the session's agent set for itself (session-wake.js), as a quiet line with its
// text and time, never as the person's words.
export function wakeLine(event, waiting) {
  const line = element('p', 'chat-notice chat-wake');
  line.dataset.id = event.id;
  const text = wakeText(event.text);
  line.title = `The wake this session's agent set for itself${waiting ? ', waiting for the agent' : ''}:\n${text}`;
  const time = element('time', 'chat-wake-time', clock(event.at));
  time.dateTime = event.at;
  line.append(icon('alarm'), element('span', 'chat-wake-label', 'Wake'), element('span', 'chat-wake-text', text), time);
  line.classList.toggle('waiting', waiting);
  return line;
}

// A message of the kernel's drawn as a quiet line, never as the person's words: a wake the
// session's agent set, or what the agent was told of a note (note-notice.js).
export function isQuiet(event) {
  return Boolean(event.sender.wake) || isNoteNotice(event);
}

export function quietLine(event, waiting) {
  return event.sender.wake ? wakeLine(event, waiting) : noteLine(event, waiting, clock);
}

// A notice of the kernel's in the chat: a centred separator, with its time when it says which
// agent took over (session-switch.js), a compaction's with the time it ended after how it
// began, and why the session cannot sleep (session-sleep.js) as a quiet line with its moon,
// its lead and its time.
export function noticeLine(event) {
  if (event.id.startsWith(SWITCHED_PREFIX)) return separator('chat-notice chat-switched', `${event.text} · ${clock(event.at)}`, 'p');
  if (event.id.startsWith(COMPACTION_PREFIX)) return compactedLine(event);
  if (!event.id.startsWith(REFUSED_PREFIX)) return separator('chat-notice', event.text, 'p');
  const line = element('p', 'chat-notice chat-sleep-refused');
  const [lead, rest] = refusedParts(event.text);
  const text = element('span', 'chat-sleep-refused-text');
  text.append(element('strong', '', lead), rest);
  const time = element('time', 'chat-wake-time', clock(event.at));
  time.dateTime = event.at;
  line.append(icon('moon'), text, time);
  return line;
}

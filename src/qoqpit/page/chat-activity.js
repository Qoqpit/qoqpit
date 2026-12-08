// The line above the message box while the agent works: a quiet moving mark, how long the
// turn has taken and what the agent does now, and how long each finished turn took, on its
// answer. Everything comes from the conversation as the kernel keeps it, with the harness's
// times, and from the session's state, so that a reload, a second page or a restarted
// kernel shows the same.

import { element, stopButton } from './chat-elements.js';
import { stateLabel } from './sidebar.js';

const NEAR = 10_000;
const TICK = 1000;
const KEYS = ['command', 'cmd', 'file_path', 'path', 'pattern', 'url', 'query', 'description', 'prompt', 'input'];
const SHELLS = new Set(['-c', '-lc']);
const INNER = /\b(?:command|cmd|file_path|path|pattern|url|query)"?\s*:\s*"((?:[^"\\]|\\.)*)"/;
const ASKED = 'Choose an answer below, or answer in the terminal.';
const ANNOUNCED = { working: 'The agent is working.', compacting: 'The agent is compacting the conversation.' };

function isInput(event) {
  return event.kind === 'message' && event.sender.kind !== 'agent';
}

function isAnswer(event) {
  return event.kind === 'message' && event.sender.kind === 'agent';
}

// Where each turn begins: a message to the agent, unless the agent was still at its tools
// when it came, which joins the turn under way; and a notice right after an answer, such
// as a background task's report, which starts a turn the agent began by itself.
export function turnStarts(events) {
  const starts = [];
  let last = null;
  events.forEach((event, at) => {
    if (event.kind === 'notice') {
      if (last !== null && isAnswer(last)) starts.push(at);
      return;
    }
    if (isInput(event) && last?.kind !== 'tool') starts.push(at);
    last = event;
  });
  return starts;
}

// The turn under way: the index of its first event, when it is among those read, and when
// it began. A message given near the moment the agent began working starts it too, after a
// turn stopped at its tools; with no start read, the turn began when the agent began working.
export function currentTurn(events, session) {
  const since = Date.parse(session.since);
  let start = turnStarts(events).at(-1) ?? null;
  const given = events.findLastIndex((event) => isInput(event) && Math.abs(Date.parse(event.at) - since) <= NEAR);
  if (given > (start ?? -1)) start = given;
  if (start === null) return { start: null, began: Number.isNaN(since) ? null : since };
  return { start, began: Date.parse(events[start].at) };
}

// A tool call in a few words: the tool and the most telling part of its input, whole; the
// view cuts it to fit.
export function toolWords(event) {
  let input = event.text;
  try {
    input = JSON.parse(event.text);
  } catch {
    // Not JSON: the text itself.
  }
  let words = typeof input === 'string' ? inner(input) : '';
  if (typeof input === 'object' && input !== null) {
    const key = KEYS.find((name) => typeof input[name] === 'string' || Array.isArray(input[name]));
    const value = key === undefined ? Object.values(input).find((each) => typeof each === 'string') ?? '' : input[key];
    words = Array.isArray(value) ? commandLine(value) : key === 'input' ? inner(value) : value;
  }
  return { tool: event.tool ?? 'Tool', words: words.replace(/\s+/g, ' ').trim() };
}

// Code that calls a tool, as an agent may send its tool call: that call's command or path.
function inner(code) {
  const found = INNER.exec(code);
  if (found === null) return code;
  try {
    return JSON.parse(`"${found[1]}"`);
  } catch {
    return found[1];
  }
}

function commandLine(parts) {
  const texts = parts.filter((part) => typeof part === 'string');
  return texts.length === 3 && SHELLS.has(texts[1]) ? texts[2] : texts.join(' ');
}

// What the agent does now: the newest tool call of the turn that has not returned, or
// writing after its words, or thinking.
export function doing(events, start) {
  const turn = start === null ? events : events.slice(start + 1);
  const running = turn.findLast((event) => event.kind === 'tool' && (event.result === null || event.result === undefined));
  if (running !== undefined) return { kind: 'tool', ...toolWords(running) };
  const newest = turn.findLast((event) => event.kind !== 'notice');
  return { kind: newest !== undefined && isAnswer(newest) ? 'writing' : 'thinking' };
}

// How long each finished turn took, by the id of the answer it ended with: from its start
// to that answer. The turn under way, and one whose start was not read, have none.
export function turnLengths(events, under = false) {
  const starts = turnStarts(events);
  const lengths = new Map();
  starts.forEach((start, index) => {
    if (under && index === starts.length - 1) return;
    const end = starts[index + 1] ?? events.length;
    const last = events.slice(start + 1, end).findLast((event) => event.kind !== 'notice');
    if (last === undefined || !isAnswer(last)) return;
    const length = Date.parse(last.at) - Date.parse(events[start].at);
    if (length >= TICK) lengths.set(last.id, length);
  });
  return lengths;
}

// A length of time as the line shows it: `8s`, `2m 05s`, `1h 04m`.
export function duration(ms) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${String(seconds % 60).padStart(2, '0')}s`;
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`;
}

// `text` cut in its middle to `keep` characters, the cut marked, so that both its start and
// its end stay readable.
export function middleCut(text, keep) {
  if (text.length <= keep) return text;
  const room = Math.max(0, keep - 1);
  const head = Math.ceil(room / 2);
  return `${text.slice(0, head)}…${text.slice(text.length - (room - head))}`;
}

// What the line shows for a session: whether the agent works or compacts, since when, and
// what it does now.
export function activity(session, events, changes = null) {
  const making = changes?.id === session.id && changes.making?.kind === 'compaction' ? changes.making : null;
  if (making !== null) return { kind: 'compacting', began: Date.parse(making.since ?? making.at), doing: null };
  if (session.state !== 'working') return null;
  const { start, began } = currentTurn(events, session);
  return { kind: 'working', began, doing: doing(events, start) };
}

// The chat's state line, which this part draws while the agent works, and the lengths of the
// finished turns on their answers. `answering` says whether an answer to the agent's question
// is on its way from the chat, which the question's card then shows in place of the note.
export class ActivityLine {
  constructor({ kernel, items, stop, answering = () => false }) {
    this.kernel = kernel;
    this.answering = answering;
    this.items = items;
    this.session = null;
    this.changes = null;
    this.shown = null;
    this.timer = null;
    this.status = element('div', 'chat-status');
    this.dot = element('span', 'dot');
    this.label = element('span', 'chat-state');
    this.elapsed = element('span', 'chat-elapsed');
    this.doing = element('span', 'chat-doing');
    this.tool = element('span', 'chat-doing-tool');
    this.words = element('span', 'chat-doing-words');
    this.doing.append(this.tool, this.words);
    this.note = element('span', 'chat-state-note');
    this.stop = stopButton(stop);
    this.announce = element('span', 'chat-announce');
    this.announce.setAttribute('role', 'status');
    this.status.append(this.dot, this.label, this.elapsed, this.doing, this.note, this.stop, this.announce);
    new ResizeObserver(() => this.fit()).observe(this.status);
    kernel.on('kernel.sessions.changes.changed', (state) => this.changed(state));
    kernel.onReady(() => this.load());
  }

  // After the chat drew `session` and its `conversation`; `capabilities` are its harness's.
  draw(session, conversation, capabilities = {}) {
    const other = session.id !== this.session?.id;
    this.session = session;
    this.events = conversation.events;
    const answering = this.answering();
    if (session.question || answering) this.note.textContent = answering ? '' : session.reason ?? ASKED;
    this.note.hidden = this.note.textContent === '';
    if (other) {
      this.changes = null;
      this.offered = capabilities?.changes?.includes('compaction') ?? false;
      this.load();
    }
    this.now = activity(session, this.events, this.changes);
    this.drawLine();
    this.drawLengths();
  }

  async load() {
    const id = this.session?.id;
    if (!id || !this.offered || this.session.state === 'ended') return;
    try {
      const state = await this.kernel.call('kernel.sessions.changes', { id });
      this.changed(state);
    } catch {
      // Without the changes, a compaction asked for is not shown under way.
    }
  }

  changed(state) {
    if (state.id !== this.session?.id) return;
    this.changes = state;
    this.now = activity(this.session, this.events ?? [], state);
    this.drawLine();
  }

  drawLine() {
    const { now } = this;
    this.dot.toggleAttribute('data-moving', now !== null);
    this.elapsed.hidden = now === null || now.began === null || Number.isNaN(now.began);
    this.doing.hidden = now?.doing == null;
    this.label.textContent = now?.kind === 'compacting' ? 'Compacting' : stateLabel(this.session);
    if (now?.doing) this.drawDoing(now.doing);
    const said = ANNOUNCED[now?.kind] ?? '';
    if (said !== this.shown) {
      this.shown = said;
      this.announce.textContent = said;
    }
    this.tick();
    if (now !== null && this.timer === null) this.timer = setInterval(() => this.tick(), TICK);
    if (now === null && this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  drawDoing(now) {
    const words = now.kind === 'tool' ? now.words : '';
    const tool = now.kind === 'tool' ? (words ? `${now.tool}:` : now.tool) : now.kind === 'writing' ? 'Writing' : 'Thinking';
    this.doing.title = words ? `${now.tool}: ${words}` : tool;
    this.doing.dataset.kind = now.kind;
    if (this.tool.textContent === tool && this.full === words) return;
    this.tool.textContent = tool;
    this.full = words;
    this.fit();
  }

  // The tool's words, cut in their middle until they fit the line.
  fit() {
    if (this.doing.hidden || !this.full) {
      this.words.textContent = this.full ?? '';
      return;
    }
    this.words.textContent = this.full;
    if (this.words.clientWidth === 0 || this.words.scrollWidth <= this.words.clientWidth) return;
    let low = 1;
    let high = this.full.length - 1;
    while (low < high) {
      const keep = Math.ceil((low + high) / 2);
      this.words.textContent = middleCut(this.full, keep);
      if (this.words.scrollWidth <= this.words.clientWidth) low = keep;
      else high = keep - 1;
    }
    this.words.textContent = middleCut(this.full, low);
  }

  tick() {
    if (!this.status.isConnected && this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
    if (this.now === null || this.elapsed.hidden || document.hidden) return;
    this.elapsed.textContent = duration(Date.now() - this.now.began);
  }

  drawLengths() {
    const under = this.session.state === 'working' || this.session.waitingFor === 'permission';
    const lengths = turnLengths(this.events, under);
    for (const mark of this.items.querySelectorAll('.msg-took')) {
      if (!lengths.has(mark.closest('[data-id]')?.dataset.id)) mark.remove();
    }
    for (const [id, length] of lengths) {
      const time = this.items.querySelector(`article[data-id="${CSS.escape(id)}"] .msg-time`);
      if (time === null) continue;
      let mark = time.parentNode.querySelector('.msg-took');
      if (mark === null) {
        mark = element('span', 'msg-took');
        time.after(mark);
      }
      mark.textContent = `Worked for ${duration(length)}`;
    }
  }
}

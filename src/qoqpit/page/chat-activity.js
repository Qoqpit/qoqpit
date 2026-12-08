// The session's state at the end of the chat: while the agent works, a pulsing mark, how
// long the turn has taken and what the agent does now; a compaction under way, whoever began
// it; how long each finished turn took, under its answer; and what still runs in the
// background after the answer, each with its own time, apart from the agent's own work.
// Everything comes from the conversation as the kernel keeps it, with the harness's times,
// and from the session's state and side work (`work`), so that a reload, a second page or a
// restarted kernel shows the same.

import { clock, element, separator } from './chat-elements.js';
import { stateLine } from './chat-model.js';
import { fullness } from './context-ring.js';
import { icon } from './icons.js';
import { switchFailure } from './session-switch.js';

const NEAR = 10_000;
const TICK = 1000;
const KEYS = ['command', 'cmd', 'file_path', 'path', 'pattern', 'url', 'query', 'description', 'prompt', 'input'];
const SHELLS = new Set(['-c', '-lc']);
const INNER = /\b(?:command|cmd|file_path|path|pattern|url|query)"?\s*:\s*"((?:[^"\\]|\\.)*)"/;
const ASKED = 'Choose an answer below, or answer in the terminal.';
const ANNOUNCED = { working: 'The agent is working.', compacting: 'The agent is compacting the conversation.' };
const ENDED = { ended: 'This session ended.', interrupted: 'This session was interrupted.', unknown: 'This session may have stopped.' };
const RESUME = 'Resume it to go on with the same conversation.';
const IN_BACKGROUND = { command: 'Running in the background', subagent: 'Subagent in the background' };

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

// Who began a compaction: the agent by itself, at the share of its context the ring shows,
// or a request; nothing where the harness does not say.
export function startedBy(trigger, session, agent) {
  if (trigger === 'manual') return 'Started on request';
  if (trigger !== 'auto') return null;
  const context = session.context ?? null;
  return context === null ? `Started by ${agent}` : `Started by ${agent} at ${Math.round(fullness(context).share * 100)}% of the context`;
}

// What the line shows for a session: whether the agent works or compacts, whoever began the
// compaction, since when, and what it does now or who began it.
export function activity(session, events, changes = null, agent = 'the agent') {
  const making = changes?.id === session.id && changes.making?.kind === 'compaction' ? changes.making : null;
  const compacting = session.work?.compacting ?? null;
  if (compacting !== null || making !== null) {
    const trigger = compacting?.trigger ?? 'manual';
    const started = startedBy(trigger, session, agent);
    const doing = started === null ? null : { kind: 'started', tool: started, words: '' };
    return { kind: 'compacting', began: Date.parse(compacting?.since ?? making.since ?? making.at), doing };
  }
  if (session.state !== 'working') return null;
  const { start, began } = currentTurn(events, session);
  return { kind: 'working', began, doing: doing(events, start) };
}

// What runs in the background, when the agent's program runs: nothing for a session that
// ended or whose harness cannot tell.
export function background(session) {
  return session.state === 'ended' ? [] : session.work?.background ?? [];
}

// How the session's state is drawn: `working` while the agent works or compacts, `quiet`
// while it starts, `waiting` for the person, `ended` once it ended, or nothing when idle.
export function lookOf(state, now) {
  if (now !== null) return 'working';
  if (state === 'starting' || state === 'working') return 'quiet';
  if (state === 'waiting') return 'waiting';
  return state in ENDED ? 'ended' : null;
}

// The session's state at the end of the conversation, which this part draws: while the agent
// works, a pulsing mark, the turn's time, Esc to stop and what the agent does now; what a
// waiting session waits for; a card for a session that ended, with New session and the way
// on, or for one whose switch to another agent failed, with its warning and time; nothing for
// an idle one. Each look keeps its height while it is shown, so that the
// chat's following of the newest message holds. And the lengths of the finished turns, each
// as a separator under its answer.
export class ActivityLine {
  // `stop` stops the turn; `create` opens the New session form; `grown` is told when the
  // state changed apart from the chat's own drawing, to keep the chat's place; `answering`
  // says whether an answer to the agent's question is on its way from the chat, which the
  // question's card then shows in place of the note.
  constructor({ kernel, items, stop, create = () => {}, grown = () => {}, answering = () => false }) {
    this.kernel = kernel;
    this.grown = grown;
    this.answering = answering;
    this.items = items;
    this.session = null;
    this.changes = null;
    this.shown = null;
    this.timer = null;
    this.status = element('div', 'chat-status');
    this.status.hidden = true;
    const mark = element('span', 'chat-mark');
    this.spin = element('span', 'chat-spin');
    this.spin.append(icon('spark'));
    this.dot = element('span', 'dot');
    this.warning = icon('warning');
    this.warning.classList.add('chat-warning');
    mark.append(this.spin, this.dot, this.warning);
    this.label = element('span', 'chat-state');
    this.elapsed = element('span', 'chat-elapsed');
    this.doing = element('span', 'chat-doing');
    this.tool = element('span', 'chat-doing-tool');
    this.words = element('span', 'chat-doing-words');
    this.doing.append(this.tool, this.words);
    this.note = element('span', 'chat-state-note');
    this.stop = element('button', 'chat-stop', 'Esc to stop');
    this.stop.type = 'button';
    this.stop.title = 'Stop the turn';
    this.stop.addEventListener('click', stop);
    this.create = element('button', 'small chat-new', 'New session');
    this.create.type = 'button';
    this.create.addEventListener('click', create);
    this.when = element('span', 'chat-when');
    this.when.hidden = true;
    this.announce = element('span', 'chat-announce');
    this.announce.setAttribute('role', 'status');
    this.status.append(mark, this.label, this.elapsed, this.stop, this.note, this.doing, this.create, this.when, this.announce);
    this.background = element('div', 'chat-background');
    this.rows = new Map();
    new ResizeObserver(() => this.fit()).observe(this.status);
    kernel.on('kernel.sessions.changes.changed', (state) => this.changed(state));
    kernel.onReady(() => this.load());
  }

  // After the chat drew `session` and its `conversation`; `capabilities` are its harness's,
  // and `agent` its name.
  draw(session, conversation, capabilities = {}, agent = 'the agent') {
    const other = session.id !== this.session?.id;
    this.session = session;
    this.agent = agent;
    this.events = conversation.events;
    this.line = stateLine(session, capabilities);
    if (other) {
      this.changes = null;
      this.offered = capabilities?.changes?.includes('compaction') ?? false;
      for (const row of this.rows.values()) row.node.remove();
      this.rows.clear();
      this.load();
    }
    this.now = activity(session, this.events, this.changes, agent);
    this.drawBackground();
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
    this.now = activity(this.session, this.events ?? [], state, this.agent);
    this.drawLine();
    this.grown();
  }

  drawLine() {
    const { now, line } = this;
    const look = lookOf(this.session.state, now);
    this.status.hidden = look === null;
    this.status.dataset.look = look ?? '';
    this.status.dataset.state = line.state;
    this.dot.dataset.state = line.state;
    this.spin.toggleAttribute('data-moving', now !== null);
    this.elapsed.hidden = now === null || now.began === null || Number.isNaN(now.began);
    this.doing.hidden = now?.doing == null;
    const failed = look === 'ended' ? switchFailure(this.session) : null;
    this.status.dataset.switch = failed ? 'failed' : '';
    this.when.hidden = !failed?.at;
    this.when.textContent = failed?.at ? clock(failed.at) : '';
    this.label.textContent = now?.kind === 'compacting' ? 'Compacting the conversation' : failed?.lead ?? (look === 'ended' ? ENDED[line.state] : line.label);
    const asked = this.answering() ? null : this.session.question ? this.session.reason ?? ASKED : line.note;
    const note = failed?.rest ?? (look === 'ended' ? line.note ?? RESUME : asked);
    this.note.textContent = note ?? '';
    this.note.hidden = note === null || look === 'working' || look === 'quiet';
    this.stop.hidden = !line.canStop;
    if (now?.doing) this.drawDoing(now.doing);
    const said = ANNOUNCED[now?.kind] ?? '';
    if (said !== this.shown) {
      this.shown = said;
      this.announce.textContent = said;
    }
    this.tick();
    const ticking = now !== null || this.rows.size > 0;
    if (ticking && this.timer === null) this.timer = setInterval(() => this.tick(), TICK);
    if (!ticking && this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  // A framed row for each command or subagent still running in the background: what it is,
  // what it runs, and its own time, kept while it runs.
  drawBackground() {
    const tasks = background(this.session);
    const ids = new Set(tasks.map((task) => task.id));
    for (const [id, row] of this.rows) {
      if (!ids.has(id)) {
        row.node.remove();
        this.rows.delete(id);
      }
    }
    for (const task of tasks) {
      let row = this.rows.get(task.id);
      if (row === undefined) {
        const node = element('div', 'chat-bg-row');
        node.dataset.kind = task.kind;
        const what = element('span', 'chat-bg-what', task.label);
        what.title = task.label;
        const time = element('span', 'chat-bg-time');
        node.append(element('span', 'chat-bg-spin'), element('span', 'chat-bg-label', IN_BACKGROUND[task.kind] ?? IN_BACKGROUND.command), what, time);
        node.setAttribute('aria-label', `${IN_BACKGROUND[task.kind] ?? IN_BACKGROUND.command}: ${task.label}`);
        row = { node, time, since: Date.parse(task.since) };
        this.rows.set(task.id, row);
      }
      this.background.append(row.node);
    }
  }

  drawDoing(now) {
    const words = now.kind === 'tool' ? now.words : '';
    const named = now.kind === 'tool' || now.kind === 'started';
    const tool = named ? now.tool : now.kind === 'writing' ? 'Writing' : 'Thinking';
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
    if (document.hidden) return;
    for (const row of this.rows.values()) row.time.textContent = duration(Date.now() - row.since);
    if (this.now === null || this.elapsed.hidden) return;
    this.elapsed.textContent = duration(Date.now() - this.now.began);
  }

  // Each finished turn's length, as a separator at the end of its answer.
  drawLengths() {
    const under = this.session.state === 'working' || this.session.waitingFor === 'permission';
    const lengths = turnLengths(this.events, under);
    for (const mark of this.items.querySelectorAll('.msg-took')) {
      if (!lengths.has(mark.closest('[data-id]')?.dataset.id)) mark.remove();
    }
    for (const [id, length] of lengths) {
      const answer = this.items.querySelector(`article[data-id="${CSS.escape(id)}"]`);
      if (answer === null) continue;
      const took = `Worked for ${duration(length)}`;
      const mark = answer.querySelector(':scope > .msg-took');
      if (mark === null) answer.append(separator('msg-took', took));
      else if (mark.textContent !== took) mark.firstChild.textContent = took;
    }
  }
}

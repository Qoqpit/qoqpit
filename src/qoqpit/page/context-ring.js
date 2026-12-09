// The ring after the session's name in its head: how full its conversation is, by the figures
// its harness reads (`context` in the session's info), with its share beside it (hidden on a
// telephone), the share and the sizes in its tooltip and the meaning of its colour in words.
// A click opens a panel that asks the agent to compact the conversation now with its own
// command (`kernel.sessions.change`, kind `compaction`): the request waits while the agent
// works and can be withdrawn, a compaction under way is shown on the ring and in the panel,
// and its end with the sizes before and after, or the refusal with its reason. Change the limit sets the size at which the agent
// compacts by itself (kind `compact`), from a menu of the sizes its harness offers, waiting
// like a compaction while the agent works. Without a window or the agent's own share there is
// no ring.

import { Menu } from './menu.js';
import { RUNNING, changeRows, keptWhere, outcomeLine } from './session-changes.js';

const NEAR = 0.8;
const RADIUS = 6;
const ROUND = 2 * Math.PI * RADIUS;
const MARGIN = 8;
const SVG = 'http://www.w3.org/2000/svg';

// A token count as people read it: `950`, `41.4k`, `1.2M`.
export function tokens(count) {
  if (count < 1000) return String(count);
  if (count < 1_000_000) return `${(count / 1000).toFixed(1).replace(/\.0$/, '')}k`;
  return `${(count / 1_000_000).toFixed(2).replace(/\.?0+$/, '')}M`;
}

// How full the conversation is: its share of the window, the level the ring's colour shows
// and the lines that say it, the meaning of the colour among them. Without a window, the share
// the agent itself reports, said with what it is a share of.
export function fullness(context) {
  if (context.window == null) return reported(context);
  const share = Math.min(1, context.used / context.window);
  const level = context.used >= context.limit ? 'full' : context.used >= context.limit * NEAR ? 'near' : 'normal';
  const own = context.limit < context.window;
  const lines = [`Context ${Math.round(share * 100)}% full`, `${tokens(context.used)} of ${tokens(context.window)} tokens`];
  if (own) lines.push(`The agent compacts by itself at ${tokens(context.limit)}.`);
  if (level === 'near') lines.push(own ? 'Close to the point where the agent compacts by itself.' : 'Close to the end of the context window.');
  if (level === 'full') lines.push(own ? 'At the point where the agent compacts by itself.' : 'The context window is full.');
  return { share, level, lines };
}

function reported(context) {
  const compacts = context.shareOf === 'compaction';
  const level = !compacts ? 'normal' : context.share >= 100 ? 'full' : context.share >= NEAR * 100 ? 'near' : 'normal';
  const lines = [
    `Context ${Math.round(context.share)}% full`,
    `${tokens(context.used)} tokens`,
    compacts
      ? 'A share of the size at which the agent compacts by itself, which it chooses itself.'
      : "A share of the model's whole context window, not of the point where the agent compacts by itself.",
  ];
  if (level === 'near') lines.push('Close to the point where the agent compacts by itself.');
  if (level === 'full') lines.push('At the point where the agent compacts by itself.');
  return { share: Math.min(1, context.share / 100), level, lines };
}

// What the panel says of the newest compaction: its sizes, or why it did not happen.
export function compactionLine(last) {
  if (last?.kind !== 'compaction') return null;
  if (last.outcome !== 'applied') return { text: `Not compacted: ${last.reason ?? 'the outcome is unclear'}`, failed: true };
  const sizes = last.before != null && last.after != null;
  return { text: sizes ? `Compacted from ${tokens(last.before)} to ${tokens(last.after)} tokens.` : 'Compacted the conversation.', failed: false };
}

export class ContextRing {
  constructor({ kernel, root }) {
    this.kernel = kernel;
    this.ring = root.querySelector('#context-ring');
    this.panel = root.querySelector('#context-panel');
    this.session = null;
    this.offered = false;
    this.state = null;
    this.error = null;
    this.busy = false;
    this.reading = 0;
    this.covered = false;
    this.limits = new Menu();
    this.share = document.createElement('span');
    this.share.className = 'context-pct';
    this.share.setAttribute('aria-hidden', 'true');
    this.ring.replaceChildren(drawing(), this.share);
    this.ring.addEventListener('click', () => (this.panel.hidden ? this.open() : this.close()));
    root.addEventListener('keydown', (event) => {
      if (event.code === 'Escape' && !this.panel.hidden) {
        event.preventDefault();
        this.close();
        this.ring.focus();
      }
    });
    root.addEventListener('pointerdown', (event) => {
      const inside = [this.panel, this.ring, this.limits.node].some((node) => node.contains(event.target));
      if (!this.panel.hidden && !inside) this.close();
    });
    kernel.on('kernel.sessions.changes.changed', (state) => {
      if (state.id !== this.session?.id) return;
      this.state = { ...this.state, ...state };
      this.draw();
    });
  }

  // The session shown, on every drawing of it.
  show(session, harnesses) {
    const other = session?.id !== this.session?.id;
    this.session = session;
    const harness = harnesses.find(({ id }) => id === session?.harness);
    const changes = harness?.capabilities?.changes ?? [];
    this.harness = harness?.name ?? '';
    this.offered = changes.includes('compaction');
    this.limited = changes.includes('compact');
    if (other) {
      this.state = null;
      this.error = null;
      this.close();
      if ((this.offered || this.limited) && session?.context) this.load();
    }
    this.draw();
  }

  // A sidebar tab's screen covers the session, and its ring with it, while it is shown.
  cover(covered) {
    if (covered === this.covered) return;
    this.covered = covered;
    this.draw();
  }

  async open() {
    this.panel.hidden = false;
    this.ring.setAttribute('aria-expanded', 'true');
    this.error = null;
    this.draw();
    this.place();
    await this.load();
    this.panel.querySelector('button')?.focus();
  }

  close() {
    this.limits.close(false);
    this.panel.hidden = true;
    this.ring.setAttribute('aria-expanded', 'false');
  }

  // Under the ring, moved left where the head is too narrow for it.
  place() {
    const bar = this.panel.offsetParent?.getBoundingClientRect();
    if (!bar) return;
    const from = this.ring.getBoundingClientRect().left - bar.left;
    const room = bar.width - this.panel.offsetWidth - MARGIN;
    this.panel.style.left = `${Math.max(MARGIN, Math.min(from, room))}px`;
  }

  async load() {
    const id = this.session?.id;
    const reading = ++this.reading;
    if (!id || !(this.offered || this.limited)) return;
    try {
      const options = await this.kernel.call('kernel.sessions.changes', { id });
      if (reading !== this.reading || id !== this.session?.id) return;
      this.state = options;
    } catch (error) {
      if (reading === this.reading) this.error = error.data?.reason ?? error.message;
    }
    this.draw();
  }

  // Ask for a compaction now; the answer comes once it ended, and the panel follows it
  // meanwhile from the changes the kernel announces.
  async compact() {
    await this.act(() => this.kernel.call('kernel.sessions.change', { id: this.session.id, kind: 'compaction', value: 'now' }));
  }

  async limit(value) {
    await this.act(() => this.kernel.call('kernel.sessions.change', { id: this.session.id, kind: 'compact', value }));
  }

  async withdraw(kind) {
    await this.act(async () => ({ state: await this.kernel.call('kernel.sessions.withdrawChange', { id: this.session.id, kind }) }));
  }

  async act(request) {
    const id = this.session.id;
    this.busy = true;
    this.error = null;
    this.draw();
    try {
      const answer = await request();
      if (id === this.session?.id) this.state = { ...this.state, ...answer.state };
    } catch (error) {
      if (id === this.session?.id) this.error = error.data?.reason ?? error.message;
    } finally {
      this.busy = false;
    }
    this.draw();
  }

  draw() {
    const context = this.covered ? null : this.session?.context ?? null;
    this.ring.hidden = context === null;
    if (context === null) {
      this.close();
      return;
    }
    const { share, level, lines } = fullness(context);
    const making = this.state?.making?.kind === 'compaction';
    const said = making ? [...lines, this.state.making.reason] : lines;
    this.ring.dataset.level = level;
    this.ring.classList.toggle('compacting', making);
    this.ring.title = said.join('\n');
    this.ring.setAttribute('aria-label', said.join(' '));
    this.ring.querySelector('.context-arc').setAttribute('stroke-dasharray', `${share * ROUND} ${ROUND}`);
    this.share.textContent = `${Math.round(share * 100)}%`;
    if (!this.panel.hidden) this.drawPanel(lines, level, making);
  }

  drawPanel(lines, level, making) {
    const [share, sizes, ...more] = lines;
    const parts = [paragraph('context-share', share), paragraph('context-sizes', sizes)];
    parts.push(...more.map((line, index) => paragraph(`context-note${index === more.length - 1 && level !== 'normal' ? ` ${level}` : ''}`, line)));
    const waiting = this.state?.waiting?.find((change) => change.kind === 'compaction') ?? null;
    const running = RUNNING.includes(this.session.state);
    const limit = this.limitRow();
    const actions = [];
    if (making) {
      parts.push(paragraph('context-making', this.state.making.reason));
    } else if (waiting !== null) {
      parts.push(this.waitingRow(waiting));
    } else if (!this.offered || !running) {
      if (limit === null) parts.push(paragraph('context-note', running ? 'This agent cannot compact the conversation from here.' : 'The agent is not running.'));
    } else {
      actions.push(this.button('Compact now', () => this.compact()));
    }
    if (limit !== null) actions.push(this.button('Change the limit', (button) => this.openLimits(button, limit)));
    if (actions.length > 0) {
      const row = document.createElement('div');
      row.className = 'context-actions';
      row.append(...actions);
      parts.push(row);
    }
    const limiting = this.state?.waiting?.find((change) => change.kind === 'compact') ?? null;
    if (limiting !== null) parts.push(this.waitingRow(limiting));
    const outcome = making || waiting !== null ? null : compactionLine(this.state?.last);
    if (outcome !== null) parts.push(paragraph(`context-outcome${outcome.failed ? ' failed' : ''}`, outcome.text));
    const limited = this.state?.last?.kind === 'compact' && limiting === null ? outcomeLine(this.state) : null;
    if (limited !== null) parts.push(paragraph(`context-outcome${limited.failed ? ' failed' : ''}`, limited.text));
    if (this.error !== null) parts.push(paragraph('context-outcome failed', this.error));
    const focused = this.panel.contains(document.activeElement);
    this.panel.setAttribute('aria-busy', String(this.busy || making));
    this.panel.replaceChildren(...parts);
    if (focused) this.panel.querySelector('button')?.focus();
  }

  button(label, action) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'small';
    button.textContent = label;
    button.disabled = this.busy || this.state === null;
    button.addEventListener('click', () => action(button));
    return button;
  }

  // The auto-compact size the session can change now, as the change panel's row, or null.
  limitRow() {
    if (!this.state?.kinds?.includes('compact')) return null;
    return changeRows(this.state).find((row) => row.kind === 'compact') ?? null;
  }

  openLimits(anchor, { choices, value }) {
    const rows = choices.map((choice) => ({
      label: choice.label,
      current: choice.value === value,
      action: () => choice.value !== value && this.limit(choice.value),
    }));
    const kept = this.state.compactKept ? [{ text: keptWhere(this.harness) }] : [];
    this.limits.show({ anchor, label: 'Compact by itself at', items: [{ heading: 'Compact by itself at' }, ...rows, ...kept] });
  }

  waitingRow(change) {
    const row = document.createElement('div');
    row.className = 'change-waiting';
    const words = document.createElement('div');
    const what = change.kind === 'compact' ? `Compact by itself at ${change.label}` : change.label;
    words.append(paragraph('change-waiting-what', what), paragraph('change-waiting-why', change.reason));
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'small ghost';
    button.textContent = 'Withdraw';
    button.disabled = this.busy;
    button.addEventListener('click', () => this.withdraw(change.kind));
    row.append(words, button);
    return row;
  }
}

// The ring: a quiet track and the arc of the share on it, from the top, clockwise.
function drawing() {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  for (const name of ['context-track', 'context-arc']) {
    const circle = document.createElementNS(SVG, 'circle');
    circle.setAttribute('class', name);
    circle.setAttribute('cx', '8');
    circle.setAttribute('cy', '8');
    circle.setAttribute('r', String(RADIUS));
    svg.append(circle);
  }
  return svg;
}

function paragraph(className, text) {
  const element = document.createElement('p');
  element.className = className;
  element.textContent = text;
  return element;
}

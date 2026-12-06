// The chat of the chosen session: its conversation, read in parts through
// `kernel.sessions.chat` and followed through `kernel.sessions.chat.changed`, the line
// naming its state, and the box that sends it messages. The logic is in chat-model.js.

import { INPUT_UNCERTAIN } from './api.js';
import {
  Conversation,
  Drafts,
  InputWarnings,
  OUTCOMES,
  PAGE_SIZE,
  atEnd,
  blocks,
  chatKey,
  restoredDraft,
  runLine,
  senderLabel,
  stateLine,
  toolLine,
} from './chat-model.js';
import { icon } from './icons.js';
import { markdown } from './markdown.js';
import { errorText } from './sidebar.js';

const NEAR_TOP = 300;
const NO_SESSION = 'Choose a session on the left, or start a new one with +.';

export class ChatView {
  // `nameOf` gives a session's name by its id, for messages from other sessions' agents;
  // `voice`, when given, is the voice's view (voice-view.js), told what the chat shows.
  constructor({ kernel, root, storage, nameOf = () => null, voice = null }) {
    this.kernel = kernel;
    this.voice = voice;
    this.root = root;
    this.drafts = new Drafts(storage);
    this.nameOf = nameOf;
    this.session = null;
    this.conversation = new Conversation();
    this.ticket = 0;
    this.synced = false;
    this.following = true;
    this.position = 0;
    this.errors = new Map();
    this.inputWarnings = new InputWarnings();
    this.removing = new Set();
    this.nodes = new Map();
    this.open = new Set();
    this.texts = new WeakMap();
    this.build();
    kernel.on('kernel.sessions.chat.changed', (change) => this.changed(change));
    kernel.onReady(({ reload }) => this.ready(reload));
  }

  build() {
    this.view = element('div', 'chat-view');
    this.list = element('div', 'chat-list');
    this.list.setAttribute('role', 'log');
    this.list.tabIndex = 0;
    this.earlier = element('p', 'chat-earlier');
    this.earlierText = element('span', 'chat-earlier-text');
    this.retry = element('button', 'chat-retry', 'Try again');
    this.retry.type = 'button';
    this.retry.addEventListener('click', () => this.loadOlder({ asked: true }));
    this.earlier.append(this.earlierText, this.retry);
    this.items = element('div', 'chat-items');
    this.queue = element('div', 'chat-queue');
    this.list.append(this.earlier, this.items, this.queue);
    this.list.addEventListener('scroll', () => this.scrolled());
    this.latest = iconButton('down', 'Jump to the newest', () => this.toNewest());
    this.latest.classList.add('chat-latest');
    this.status = element('div', 'chat-status');
    this.dot = element('span', 'dot');
    this.label = element('span', 'chat-state');
    this.note = element('span', 'chat-state-note');
    this.stop = element('button', 'chat-stop', 'Stop');
    this.stop.type = 'button';
    this.stop.prepend(icon('stop'));
    this.stop.addEventListener('click', () => this.stopTurn());
    this.status.append(this.dot, this.label, this.note, this.stop);
    this.unsent = element('p', 'chat-unsent');
    this.unsent.setAttribute('role', 'alert');
    this.compose = this.buildCompose();
    const foot = element('div', 'chat-foot');
    foot.append(this.latest, this.status, this.unsent, this.compose);
    this.voice?.attach({ compose: this.compose, box: this.box, foot, before: this.send });
    this.view.append(this.list, foot);
    this.empty = element('p', 'placeholder', NO_SESSION);
  }

  buildCompose() {
    const compose = element('form', 'chat-compose');
    this.box = element('textarea', 'chat-text');
    this.box.rows = 1;
    this.box.setAttribute('aria-label', 'Message');
    this.box.addEventListener('input', () => this.session && this.drafts.set(this.session.id, this.box.value));
    this.box.addEventListener('keydown', (event) => this.key(event));
    this.send = iconButton('send', 'Send', () => {});
    this.send.type = 'submit';
    this.send.classList.add('chat-send');
    compose.append(this.box, this.send);
    compose.addEventListener('submit', (event) => {
      event.preventDefault();
      this.sendMessage();
    });
    return compose;
  }

  // Show `session`, or none, `visible` or hidden behind another view. Shown again, it keeps
  // its conversation and its place in it and only takes the session's new state.
  show(session, visible = true) {
    const before = this.session?.id ?? null;
    this.session = session;
    this.voice?.show(session, visible);
    if (session === null) {
      this.root.replaceChildren(this.empty);
      this.ticket += 1;
      return;
    }
    if (this.view.parentNode !== this.root) this.root.replaceChildren(this.view);
    if (session.id !== before) {
      this.box.value = this.drafts.get(session.id);
      this.following = true;
      this.load();
    } else {
      this.restore();
    }
    this.drawState();
  }

  async load() {
    const ticket = ++this.ticket;
    const { id } = this.session;
    this.conversation = new Conversation();
    this.loadingOlder = false;
    this.stalled(false);
    this.nodes = new Map();
    this.items.replaceChildren(element('p', 'chat-loading', 'Loading…'));
    this.queue.replaceChildren();
    this.earlier.hidden = true;
    this.latest.hidden = true;
    try {
      const page = await this.kernel.call('kernel.sessions.chat', { id, limit: PAGE_SIZE });
      if (ticket !== this.ticket) return;
      this.synced = true;
      this.conversation.load(page);
      this.inputWarnings.reconcile(id, page.waiting);
      this.items.replaceChildren();
      this.draw();
      this.toNewest();
    } catch (error) {
      if (ticket !== this.ticket) return;
      this.synced = false;
      this.items.replaceChildren(element('p', 'chat-error', `The conversation cannot be read: ${errorText(error)}`));
    }
  }

  // After a new connection: read everything again when the events missed are lost,
  // otherwise read older parts again where they stopped.
  ready(reload) {
    if (this.session === null) return;
    if (reload || !this.synced) {
      this.load();
    } else if (this.stopped) {
      this.stalled(false);
      this.fill();
    }
  }

  // Read the part before the oldest event shown. A part that fails, or brings nothing
  // new, stops reading by itself until the person asks again or the kernel is reached
  // again; what is shown stays.
  async loadOlder({ asked = false } = {}) {
    const { conversation } = this;
    if (this.loadingOlder || (this.stopped && !asked) || !conversation.more || conversation.events.length === 0) return;
    this.loadingOlder = true;
    this.stalled(false);
    const ticket = this.ticket;
    const params = { id: this.session.id, limit: PAGE_SIZE, before: conversation.events[0].id };
    let added = 0;
    try {
      const page = await this.kernel.call('kernel.sessions.chat', params);
      if (ticket !== this.ticket) return;
      const { scrollHeight, scrollTop } = this.list;
      added = conversation.older(page);
      this.draw();
      this.list.scrollTop = scrollTop + this.list.scrollHeight - scrollHeight;
      this.position = this.list.scrollTop;
    } catch {
      // Stopped below; the conversation shown stays.
    } finally {
      if (ticket === this.ticket) this.loadingOlder = false;
    }
    if (ticket !== this.ticket) return;
    if (added === 0 && conversation.more) this.stalled(true);
    else this.fill();
  }

  stalled(stopped) {
    this.stopped = stopped;
    this.earlierText.textContent = stopped ? 'Earlier messages could not be read.' : 'Loading earlier messages…';
    this.retry.hidden = !stopped;
  }

  // Read older parts while the list is too short to scroll, or still near its top.
  fill() {
    if (this.list.clientHeight > 0 && this.list.scrollTop < NEAR_TOP) this.loadOlder();
  }

  changed(change) {
    this.voice?.changed(change);
    this.inputWarnings.changed(change);
    if (change.session !== this.session?.id || !this.conversation.change(change)) return;
    this.redraw();
  }

  redraw() {
    this.draw();
    if (this.following) this.toNewest();
    else this.latest.hidden = false;
  }

  draw() {
    const { conversation } = this;
    this.earlier.hidden = !conversation.more;
    const drawn = blocks(conversation.events).map((block) => this.block(block));
    const kept = new Set(drawn);
    for (const node of [...this.items.children]) if (!kept.has(node)) node.remove();
    let next = this.items.firstChild;
    for (const node of drawn) {
      if (node === next) next = next.nextSibling;
      else this.items.insertBefore(node, next);
    }
    this.queue.replaceChildren(...conversation.waiting.map((event) => this.message(event, true)));
    this.drawError();
  }

  block(block) {
    const known = this.nodes.get(block.key);
    if (known && known.events.length === block.events.length && known.events.every((e, i) => e === block.events[i])) {
      return known.node;
    }
    let node;
    if (block.kind === 'notice') node = element('p', 'chat-notice', block.events[0].text);
    else if (block.kind === 'message') node = this.message(block.events[0], false);
    else node = block.events.length === 1 ? this.tool(block.events[0]) : this.run(block);
    this.nodes.set(block.key, { events: block.events, node });
    return node;
  }

  message(event, waiting) {
    const { kind } = event.sender;
    const node = element('article', `msg ${kind === 'kernel' ? 'agent' : kind}`);
    node.dataset.id = event.id;
    const from = senderLabel(event.sender, this.nameOf);
    if (from !== null && kind === 'session') node.append(element('div', 'msg-from', from));
    const body = element('div', 'msg-body');
    if (kind === 'agent') {
      body.classList.add('markdown');
      body.append(this.formatted(event));
    } else {
      body.textContent = event.text;
    }
    node.append(body);
    const foot = element('div', 'msg-foot');
    const time = element('time', 'msg-time', clock(event.at));
    time.dateTime = event.at;
    foot.append(time);
    if (waiting) foot.append(element('span', 'msg-mark', event.uncertain ? 'Receipt uncertain' : 'Waiting for the agent'));
    if (kind === 'agent') this.voice?.decorate(foot, event);
    if (event.uncertain && !waiting) foot.append(element('span', 'msg-mark', 'May have been typed in the terminal'));
    if (event.notDeliveredReason) foot.append(element('span', 'msg-mark', 'Not delivered'));
    if ((waiting || event.notDeliveredReason) && kind === 'person') foot.append(this.removeButton(event));
    node.append(foot);
    if (waiting && (event.uncertain || event.waitingReason)) {
      const warning = element('p', 'msg-check-draft', event.waitingReason ?? 'Check the terminal before removing this message. A draft left there can join the next message. This message may still appear in the conversation.');
      warning.id = `check-draft-${event.id}`;
      node.append(warning);
    }
    if (event.notDeliveredReason) node.append(element('p', 'msg-check-draft', event.notDeliveredReason));
    node.classList.toggle('waiting', waiting);
    return node;
  }

  removeButton(event) {
    const { id } = this.session;
    const button = element('button', 'msg-remove', 'Remove');
    button.type = 'button';
    button.setAttribute('aria-label', 'Remove waiting message');
    if (event.uncertain || event.waitingReason) button.setAttribute('aria-describedby', `check-draft-${event.id}`);
    button.disabled = this.removing.has(event.id);
    button.addEventListener('click', () => this.removeWaiting(id, event.id, button));
    return button;
  }

  async removeWaiting(id, event, button) {
    if (this.removing.has(event)) return;
    this.removing.add(event);
    button.disabled = true;
    this.errors.delete(id);
    try {
      const { outcome, reason } = await this.kernel.call('kernel.sessions.removeWaiting', { id, event });
      if (outcome === 'alreadyTaken') this.errors.set(id, reason);
    } catch (error) {
      this.errors.set(id, errorText(error));
    } finally {
      this.removing.delete(event);
      if (id === this.session?.id) {
        this.draw();
        this.drawState();
      }
    }
  }

  formatted(event) {
    let html = this.texts.get(event);
    if (html === undefined) {
      html = markdown(event.text);
      this.texts.set(event, html);
    }
    return html.cloneNode(true);
  }

  tool(event) {
    const line = toolLine(event);
    const node = this.foldable('tool', event.id, () => toolDetail(event));
    node.dataset.outcome = line.outcome;
    node.summary.append(
      element('span', 'tool-name', line.name),
      element('span', 'tool-hint', line.hint),
      element('span', 'tool-outcome', OUTCOMES[line.outcome]),
    );
    return node.root;
  }

  run(block) {
    const line = runLine(block.events);
    const node = this.foldable('tools', block.key, () => block.events.map((event) => this.tool(event)));
    node.dataset.outcome = line.outcome;
    const outcome = line.failed ? `${line.failed} failed` : OUTCOMES[line.outcome];
    node.summary.append(
      element('span', 'tool-name', line.count),
      element('span', 'tool-hint', line.tools),
      element('span', 'tool-outcome', outcome),
    );
    return node.root;
  }

  // A line opened on demand; what it holds is drawn when it is first opened, and stays
  // open while the conversation changes around it.
  foldable(className, key, content) {
    const root = element('details', className);
    const summary = element('summary', 'fold-line');
    const inside = element('div', 'fold-content');
    root.append(summary, inside);
    const fill = () => inside.childElementCount === 0 && inside.append(...content());
    root.addEventListener('toggle', () => {
      if (root.open) {
        this.open.add(key);
        fill();
      } else {
        this.open.delete(key);
      }
    });
    if (this.open.has(key)) {
      root.open = true;
      fill();
    }
    return { root, summary, dataset: root.dataset };
  }

  drawState() {
    const line = stateLine(this.session);
    this.dot.dataset.state = line.state;
    this.label.textContent = line.label;
    this.note.textContent = line.note ?? '';
    this.note.hidden = line.note === null;
    this.status.dataset.state = line.state;
    this.stop.hidden = !line.canStop;
    this.box.disabled = !line.canSend;
    this.send.disabled = !line.canSend;
    this.box.placeholder = line.canSend ? `Message ${this.session.name}` : 'This session has ended';
    this.voice?.stateChanged(this.session);
    this.drawError();
  }

  drawError() {
    const error = this.inputWarnings.forWaiting(this.conversation.waiting) ?? this.errors.get(this.session.id) ?? null;
    this.unsent.hidden = error === null;
    this.unsent.textContent = error ?? '';
  }

  key(event) {
    const action = chatKey(event, { working: this.session?.state === 'working' });
    if (action === null) return;
    event.preventDefault();
    if (action === 'send') this.sendMessage();
    else if (action === 'stop') this.stopTurn();
    else this.toNewest();
  }

  // Send what the box holds. Restore a refused message to its session's draft.
  async sendMessage() {
    const { id } = this.session ?? {};
    const text = this.box.value;
    if (id === undefined || text.trim() === '' || this.box.disabled) return;
    this.box.value = '';
    this.drafts.set(id, '');
    this.errors.delete(id);
    this.drawState();
    try {
      await this.say(id, text);
    } catch (error) {
      const shown = id === this.session?.id;
      if (error.code === INPUT_UNCERTAIN) {
        const tracked = this.inputWarnings.note(id, error.data?.event, error.message, shown ? this.conversation : null);
        if (!tracked) this.errors.set(id, error.message);
        if (shown) this.drawError();
        return;
      }
      const draft = restoredDraft(text, shown ? this.box.value : this.drafts.get(id));
      this.drafts.set(id, draft);
      this.errors.set(id, `Not sent: ${errorText(error)}`);
      if (shown) {
        this.box.value = draft;
        this.drawState();
      }
    }
  }

  // Send `text` to the session `id` as the person's message, with an instruction for the
  // agent alone when given, and show it once; the kernel's answer, or its refusal.
  async say(id, text, instruction = null) {
    if (id === this.session?.id) this.following = true;
    const params = instruction === null ? { id, text } : { id, text, instruction };
    const sent = await this.kernel.call('kernel.sessions.send', params);
    if (id === this.session?.id && this.conversation.sent(sent.event)) this.redraw();
    return sent;
  }

  async stopTurn() {
    const { id } = this.session;
    try {
      await this.kernel.call('kernel.sessions.stop', { id });
    } catch (error) {
      this.errors.set(id, `Not stopped: ${errorText(error)}`);
      if (id === this.session?.id) this.drawState();
    }
  }

  scrolled() {
    if (this.list.clientHeight === 0) return;
    this.following = atEnd(this.list);
    this.position = this.list.scrollTop;
    if (this.following) this.latest.hidden = true;
    if (this.list.scrollTop < NEAR_TOP) this.loadOlder();
  }

  toNewest() {
    this.following = true;
    this.latest.hidden = true;
    this.list.scrollTop = this.list.scrollHeight;
    this.position = this.list.scrollTop;
    this.fill();
  }

  // Shown again after being hidden: back to the newest, or to where the person was.
  restore() {
    if (this.following) this.list.scrollTop = this.list.scrollHeight;
    else if (this.list.scrollTop !== this.position) this.list.scrollTop = this.position;
  }
}

function toolDetail(event) {
  const parts = [element('pre', 'tool-input', event.text)];
  if (event.result !== null && event.result !== undefined) {
    parts.push(element('pre', `tool-result${event.error ? ' failed' : ''}`, event.result));
  }
  return parts;
}

function clock(at) {
  return new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(name, label, onClick) {
  const button = element('button', 'icon');
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.append(icon(name));
  button.addEventListener('click', onClick);
  return button;
}

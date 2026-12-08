// The chat of the chosen session: its conversation, read in parts through
// `kernel.sessions.chat` and followed through `kernel.sessions.chat.changed`, the line
// naming its state, and the box that sends it messages. The logic is in chat-model.js.

import { Submissions, pageStorage } from './api.js';
import { ActivityLine } from './chat-activity.js';
import {
  Conversation,
  Drafts,
  InputWarnings,
  OUTCOMES,
  PAGE_SIZE,
  SEND,
  applySendFailure,
  atEnd,
  blocks,
  chatKey,
  restoredDraft,
  runLine,
  sendScope,
  senderLabel,
  stateLine,
  stopSession,
  toolLine,
} from './chat-model.js';
import { chatCompose, clock, toolDetail, element, iconButton, messageResult, sendAlert, wakeLine } from './chat-elements.js';
import { answer, colourCode } from './markdown.js';
import { errorText } from './sidebar.js';

const NEAR_TOP = 300;
const NO_SESSION = 'Choose a session on the left, or start a new one with +.';

export class ChatView {
  // `nameOf` gives a session's name by its id, for messages from other sessions' agents;
  // `voice`, when given, is the voice's view (voice-view.js), told what the chat shows.
  constructor({ kernel, root, storage, submissions = new Submissions(kernel, pageStorage(() => storage)), nameOf = () => null, voice = null }) {
    this.kernel = kernel;
    this.submissions = submissions;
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
    this.activity = new ActivityLine({ kernel: this.kernel, items: this.items, stop: () => this.stopTurn() });
    ({ status: this.status, dot: this.dot, label: this.label, note: this.note, stop: this.stop } = this.activity);
    ({ root: this.unsent, show: this.showSendAlert } =
      sendAlert(() => this.retryMessage(), () => this.dismissMessage()));
    ({ compose: this.compose, box: this.box, send: this.send } = chatCompose(
      (text) => this.session && this.drafts.set(this.session.id, text),
      (event) => this.key(event),
      () => this.sendMessage(),
    ));
    const foot = element('div', 'chat-foot');
    foot.append(this.latest, this.status, this.unsent, this.compose);
    this.voice?.attach({ compose: this.compose, box: this.box, foot, before: this.send });
    this.view.append(this.list, foot);
    this.empty = element('p', 'placeholder', NO_SESSION);
  }

  // Show `session`, or none, `visible` or hidden behind another view. Shown again, it keeps
  // its conversation and its place in it and only takes the session's new state.
  show(session, visible = true, capabilities = {}) {
    const before = this.session?.id ?? null;
    this.session = session;
    this.capabilities = capabilities;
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
    this.activity.draw(this.session, conversation, this.capabilities);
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
    if (event.sender.wake) return wakeLine(event, waiting);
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
    node.append(body, ...messageResult(event));
    const foot = element('div', 'msg-foot');
    const time = element('time', 'msg-time', clock(event.at));
    time.dateTime = event.at;
    foot.append(time);
    if (waiting && !event.result) foot.append(element('span', 'msg-mark', event.uncertain ? 'Receipt uncertain' : 'Waiting for the agent'));
    if (kind === 'agent') this.voice?.decorate(foot, event);
    if (event.uncertain && !waiting) foot.append(element('span', 'msg-mark', 'May have been typed in the terminal'));
    if (event.notDeliveredReason) foot.append(element('span', 'msg-mark', 'Not delivered'));
    if (((waiting && !event.result) || event.notDeliveredReason) && kind === 'person') foot.append(this.removeButton(event));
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
      html = answer(event.text);
      this.texts.set(event, html);
    }
    return colourCode(html.cloneNode(true));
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
    const line = stateLine(this.session, this.capabilities);
    this.dot.dataset.state = line.state;
    this.label.textContent = line.label;
    this.note.textContent = line.note ?? '';
    this.note.hidden = line.note === null;
    this.status.dataset.state = line.state;
    this.stop.hidden = !line.canStop;
    this.box.disabled = !line.canSend;
    this.send.disabled = this.box.disabled;
    this.box.placeholder = line.canSend ? `Message ${this.session.name}` : 'This session has ended';
    this.voice?.stateChanged(this.session);
    this.drawError();
    this.activity.draw(this.session, this.conversation, this.capabilities);
  }

  drawError() {
    const { id } = this.session;
    const scope = sendScope(id);
    const pending = this.submissions.pending(scope) !== null;
    const active = this.submissions.active(scope);
    const error = this.inputWarnings.forWaiting(this.conversation.waiting) ?? this.errors.get(id);
    const message = error ?? (pending && !active ? 'The previous message is awaiting a result.' : null);
    this.showSendAlert(message, pending && !active, this.submissions.uncertain(scope) && !active);
  }

  key(event) {
    if (this.session === null) return;
    const { canStop } = stateLine(this.session, this.capabilities);
    const action = chatKey(event, { canStop });
    if (action === null) return;
    event.preventDefault();
    if (action === 'send') this.sendMessage();
    else if (action === 'stop') this.stopTurn();
    else this.toNewest();
  }

  async sendMessage() {
    const { id } = this.session ?? {};
    const text = this.box.value;
    if (id === undefined || text.trim() === '' || this.send.disabled) return;
    this.submissions.append(sendScope(id), { id, text });
    this.box.value = '';
    this.drafts.set(id, '');
    await this.sendNext(id);
  }

  async sendNext(id) {
    const next = this.submissions.next(sendScope(id));
    if (next !== null) await this.submitMessage(id, next.text, next.instruction);
  }

  async retryMessage() {
    const { id } = this.session;
    const pending = this.submissions.pending(sendScope(id));
    if (pending && !this.submissions.active(sendScope(id))) {
      await this.submitMessage(id, pending.text, pending.instruction);
    }
  }

  dismissMessage() {
    const { id } = this.session;
    this.submissions.dismiss(sendScope(id));
    this.drawError();
    this.sendNext(id);
  }

  async submitMessage(id, text, instruction) {
    const scope = sendScope(id);
    this.errors.delete(id);
    try {
      await this.sendToSession(id, text, instruction);
    } catch (failure) {
      const shown = id === this.session?.id;
      const error = applySendFailure(failure, {
        pending: this.submissions.pending(scope) !== null && this.submissions.next(scope) === null,
        warn: (event, text) => this.inputWarnings.note(id, event, text, shown ? this.conversation : null),
        restore: () => {
          const draft = restoredDraft(text, shown ? this.box.value : this.drafts.get(id));
          this.drafts.set(id, draft);
          if (shown) this.box.value = draft;
        },
      });
      if (error !== null) this.errors.set(id, error);
    } finally {
      if (id === this.session?.id) this.drawError();
    }
    this.sendNext(id);
  }

  async say(id, text, instruction) {
    try {
      return await this.sendToSession(id, text, instruction);
    } finally {
      this.sendNext(id);
    }
  }

  async sendToSession(id, text, instruction = null) {
    const params = instruction === null ? { id, text } : { id, text, instruction };
    const reply = this.submissions.run(sendScope(id), SEND, params);
    if (id === this.session?.id) {
      this.following = true;
      this.drawError();
    }
    try {
      const sent = await reply;
      if (id === this.session?.id && this.conversation.sent(sent.event)) this.redraw();
      return sent;
    } finally {
      if (id === this.session?.id) this.drawError();
    }
  }

  async stopTurn() {
    const { id } = this.session;
    await stopSession(this.kernel, id, this.errors);
    if (id === this.session?.id) this.drawError();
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

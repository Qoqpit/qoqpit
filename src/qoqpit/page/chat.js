// The chat of the chosen session: its conversation, read in parts through
// `kernel.sessions.chat` and followed through `kernel.sessions.chat.changed` and drawn by
// chat-items.js, its state at the end of it (chat-activity.js), and the message field
// (compose.js) with the quotes of its draft (quote-draft.js). The logic is in chat-model.js;
// where each session's chat was left is kept by chat-place.js.

import { Submissions, pageStorage } from './api.js';
import { ActivityLine } from './chat-activity.js';
import { ChatPictures } from './chat-images.js';
import { ChatItems } from './chat-items.js';
import {
  Conversation,
  Drafts,
  InputWarnings,
  PAGE_SIZE,
  SEND,
  applySendFailure,
  atEnd,
  blocks,
  chatKey,
  restoredDraft,
  sendScope,
  stateLine,
  stopSession,
  withCopyLine,
} from './chat-model.js';
import { element, iconButton, sendAlert } from './chat-elements.js';
import { ChatPlaces, goTo, placeBlock, placeOf } from './chat-place.js';
import { Composer } from './compose.js';
import { QuestionView } from './question-view.js';
import { draftOf, quoteDraft } from './quote-draft.js';
import { errorText } from './sidebar.js';

const NEAR_TOP = 300;
const REACH_PARTS = 50;
const NO_SESSION = 'Choose a session on the left, or start a new one with +.';

export class ChatView {
  // `nameOf` gives a session's name by its id, for messages from other sessions' agents;
  // `voice`, when given, is the voice's view (voice-view.js), told what the chat shows;
  // `placeOf` gives a computer's name by its id, for the line under the message field;
  // `settings`, the settings as the kernel told them, give the default answer length and
  // say whether quick answers are offered;
  // `quotes` keeps the drafts' quotes, the page's own in `storage` unless a test gives others;
  // `openFile(path)` opens a picture's file in Files.
  constructor({ kernel, root, storage, submissions = new Submissions(kernel, pageStorage(() => storage)), nameOf = () => null, voice = null, placeOf, settings = null, quotes = quoteDraft, openFile = null }) {
    this.kernel = kernel;
    this.quotes = quotes;
    quotes.use(storage);
    this.composer = new Composer({ kernel, settings, placeOf, chat: this, storage });
    this.submissions = submissions;
    this.voice = voice;
    this.root = root;
    this.drafts = new Drafts(storage);
    this.places = new ChatPlaces(storage);
    this.pending = null;
    this.placed = false;
    this.width = 0;
    this.olderRead = null;
    this.session = null;
    this.conversation = new Conversation();
    this.ticket = 0;
    this.synced = false;
    this.following = true;
    this.position = 0;
    this.errors = new Map();
    this.inputWarnings = new InputWarnings();
    this.removing = new Set();
    this.drawn = new ChatItems({
      nameOf,
      voice,
      removing: this.removing,
      remove: (id, event, button) => this.removeWaiting(id, event, button),
      session: () => this.session,
      pictures: new ChatPictures({ kernel, session: () => this.session, openFile }),
    });
    this.questions = new QuestionView({ kernel, settings, say: (id, text) => this.say(id, text) });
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
    // New session in an ended session's card opens the sidebar's form.
    const create = () => this.root.ownerDocument.getElementById('new-session')?.click();
    const grown = () => this.restore();
    this.activity = new ActivityLine({ kernel: this.kernel, items: this.items, stop: () => this.stopTurn(), create, grown, answering: () => this.questions.answering });
    this.status = this.activity.status;
    this.list.append(this.earlier, this.items, this.activity.background, this.status, this.queue);
    this.list.addEventListener('scroll', () => this.scrolled());
    // Content that grows after it was drawn (a picture that loads, a font that arrives, a
    // button added to a message) keeps the list at its end, or at the reader's place.
    const sized = new ResizeObserver(() => this.resized());
    for (const part of [this.list, this.items, this.status, this.queue]) sized.observe(part);
    this.latest = iconButton('down', 'Jump to the newest', () => this.toNewest());
    this.latest.classList.add('chat-latest');
    ({ root: this.unsent, show: this.showSendAlert } =
      sendAlert(() => this.retryMessage(), () => this.dismissMessage()));
    ({ compose: this.compose, box: this.box, send: this.send } = this.composer);
    const foot = element('div', 'chat-foot');
    foot.append(this.latest, this.questions.card, this.unsent, this.questions.quick, this.compose, this.composer.context);
    this.voice?.attach({ tools: this.composer.voiceTools, box: this.box, foot, before: this.compose });
    this.composer.attachments.dropOn(this.view);
    this.view.append(this.list, foot);
    this.empty = element('p', 'placeholder', NO_SESSION);
  }

  // Show `session`, or none, `visible` or hidden behind another view, its harness's
  // `capabilities` and name. Shown again, it keeps its conversation and its place in it and
  // only takes the session's new state.
  show(session, visible = true, capabilities = {}, agent = 'the agent') {
    const before = this.session?.id ?? null;
    this.session = session;
    this.capabilities = capabilities;
    this.agent = agent;
    this.voice?.show(session, visible);
    if (session === null) {
      this.root.replaceChildren(this.empty);
      this.ticket += 1;
      return;
    }
    if (this.view.parentNode !== this.root) this.root.replaceChildren(this.view);
    const other = session.id !== before;
    if (other) {
      this.box.value = this.drafts.get(session.id);
      this.following = true;
      this.load();
    }
    // The state is drawn before the list goes back to its place, so that its height counts.
    this.drawState();
    if (!other) this.restore();
  }

  // Read the session's latest part and open it where it was left, or at its end.
  async load() {
    const ticket = ++this.ticket;
    const { id } = this.session;
    this.conversation = new Conversation();
    this.olderRead = null;
    this.pending = null;
    this.placed = false;
    this.stalled(false);
    this.drawn.reset();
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
      this.pending = this.places.get(id);
      this.toNewest();
      if (this.pending === null) this.placed = true;
      else this.reach(ticket);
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

  // Read the part before the oldest event shown, and give the number of events it added,
  // also to a caller that asks while it is read. A part that fails, or brings nothing new,
  // stops reading by itself until the person asks again or the kernel is reached again;
  // what is shown stays.
  loadOlder({ asked = false } = {}) {
    const { conversation } = this;
    if (this.olderRead !== null) return this.olderRead;
    if ((this.stopped && !asked) || !conversation.more || this.cut || conversation.events.length === 0) return Promise.resolve(0);
    this.stalled(false);
    const ticket = this.ticket;
    this.olderRead = this.readOlder(ticket).then((added) => {
      if (ticket !== this.ticket) return 0;
      this.olderRead = null;
      if (added === 0 && conversation.more) this.stalled(true);
      else if (this.pending === null) this.fill();
      return added;
    });
    return this.olderRead;
  }

  async readOlder(ticket) {
    const { conversation } = this;
    const params = { id: this.session.id, limit: PAGE_SIZE, before: conversation.events[0].id };
    try {
      const page = await this.kernel.call('kernel.sessions.chat', params);
      if (ticket !== this.ticket) return 0;
      const { scrollHeight, scrollTop } = this.list;
      const added = conversation.older(page);
      this.draw();
      this.list.scrollTop = scrollTop + this.list.scrollHeight - scrollHeight;
      this.position = this.list.scrollTop;
      return added;
    } catch {
      return 0;
    }
  }

  // Read older parts until the block of the place the chat was left at is drawn, then go
  // there; a place no longer in the conversation, or too far back, opens it at its end.
  async reach(ticket) {
    const place = this.pending;
    for (let read = 0; placeBlock(this.items, place) === null; read += 1) {
      const added = read < REACH_PARTS && this.conversation.more ? await this.loadOlder() : 0;
      if (ticket !== this.ticket) return;
      if (added === 0) {
        this.pending = null;
        this.placed = true;
        this.toNewest();
        return;
      }
    }
    this.pending = null;
    this.placed = true;
    this.following = false;
    this.latest.hidden = false;
    this.restore();
    this.fill();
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
    const events = withCopyLine(this.shown(conversation.events), this.session?.fork, conversation.more);
    const drawn = blocks(events).map((block) => this.drawn.block(block));
    this.earlier.hidden = !conversation.more || this.cut;
    const kept = new Set(drawn);
    for (const node of [...this.items.children]) if (!kept.has(node)) node.remove();
    let next = this.items.firstChild;
    for (const node of drawn) {
      if (node === next) next = next.nextSibling;
      else this.items.insertBefore(node, next);
    }
    this.queue.replaceChildren(...this.shown(conversation.waiting).map((event) => this.drawn.message(event, true)));
    this.questions.show(this.session, conversation.events);
    this.drawError();
    this.activity.draw(this.session, conversation, this.capabilities, this.agent);
  }

  // The events drawn of those read and of those waiting: all but the kernel's word to a
  // fork's agent that it is a copy (forks.py); a side chat's (side-chat.js) only its own.
  // `cut` stops reading older parts.
  shown(events) {
    return events.filter((event) => !(event.sender?.kind === 'kernel' && event.sender.fork));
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

  drawState() {
    const line = stateLine(this.session, this.capabilities);
    this.questions.show(this.session, this.conversation.events);
    this.composer.show(this.session, line, this.capabilities);
    this.voice?.stateChanged(this.session);
    this.drawError();
    this.activity.draw(this.session, this.conversation, this.capabilities, this.agent);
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
    if (id === undefined) return;
    const text = this.composer.text(id);
    const files = this.composer.attachments.ready(id);
    if ((text.trim() === '' && files?.length === 0) || this.send.disabled) return;
    if (files === null) {
      this.errors.set(id, 'Wait until the files are sent.');
      return this.drawError();
    }
    this.submissions.append(sendScope(id), this.composer.message(id, text));
    this.box.value = '';
    this.drafts.set(id, '');
    this.quotes.clear(id);
    this.composer.attachments.take(id);
    await this.sendNext(id);
  }

  async sendNext(id) {
    const next = this.submissions.next(sendScope(id));
    if (next !== null) await this.submitMessage(id, next);
  }

  async retryMessage() {
    const { id } = this.session;
    const pending = this.submissions.pending(sendScope(id));
    if (pending && !this.submissions.active(sendScope(id))) {
      await this.submitMessage(id, pending);
    }
  }

  dismissMessage() {
    const { id } = this.session;
    this.submissions.dismiss(sendScope(id));
    this.drawError();
    this.sendNext(id);
  }

  // `params` are what `kernel.sessions.send` gets, as the submission keeps them.
  async submitMessage(id, params) {
    const scope = sendScope(id);
    const { text } = params;
    this.errors.delete(id);
    try {
      await this.post(id, params);
    } catch (failure) {
      const shown = id === this.session?.id;
      const error = applySendFailure(failure, {
        pending: this.submissions.pending(scope) !== null && this.submissions.next(scope) === null,
        warn: (event, text) => this.inputWarnings.note(id, event, text, shown ? this.conversation : null),
        restore: () => {
          // Its quotes go back above the field, the words before them into it.
          const { quotes, typed } = draftOf(text);
          this.quotes.restore(id, quotes);
          this.composer.attachments.restore(id, params.files);
          const now = shown ? this.box.value : this.drafts.get(id);
          const draft = typed === '' ? now : restoredDraft(typed, now);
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

  // A spoken message: its own instruction, never an answer length.
  async say(id, text, instruction) {
    try {
      return await this.post(id, instruction === null ? { id, text } : { id, text, instruction });
    } finally {
      this.sendNext(id);
    }
  }

  async post(id, params) {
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
    // At a new width the browser may have moved the list anywhere, to its end too; it is
    // put back first (resized).
    if (this.list.clientHeight === 0 || this.list.clientWidth !== this.width) return;
    // While the chat follows its end, only a move up is the reader's: the event of the page's
    // own scroll may come after content grew, which leaves the list where the page put it.
    if (this.following && this.list.scrollTop >= this.position - 1) this.toEnd();
    else this.following = atEnd(this.list);
    this.position = this.list.scrollTop;
    if (this.following) this.latest.hidden = true;
    if (this.placed) this.places.keep(this.session.id, this.following ? null : placeOf(this.list, this.items));
    if (this.list.scrollTop < NEAR_TOP) this.loadOlder();
  }

  // A new width, or content laid out anew or grown, move the lines: to the end while the
  // chat follows it, else back to the kept place.
  resized() {
    this.width = this.list.clientWidth;
    if (this.session === null) return;
    if (this.following) return this.toEnd();
    const place = this.placed ? this.places.get(this.session.id) : null;
    if (place !== null && goTo(this.list, this.items, place)) this.position = this.list.scrollTop;
  }

  toNewest() {
    this.following = true;
    this.latest.hidden = true;
    this.toEnd();
    this.fill();
  }

  // The page's own scroll to the end; `position` is where it left the list.
  toEnd() {
    this.list.scrollTop = this.list.scrollHeight;
    this.position = this.list.scrollTop;
  }

  // Shown again after being hidden, or at a new width: back to the newest, or to the
  // place the person left, by its block.
  restore() {
    const place = this.placed ? this.places.get(this.session.id) : null;
    if (this.following) this.toEnd();
    else if (place !== null && goTo(this.list, this.items, place)) this.position = this.list.scrollTop;
    else if (this.list.scrollTop !== this.position) this.list.scrollTop = this.position;
  }
}

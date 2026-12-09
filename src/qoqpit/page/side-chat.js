// The side chat (side_chats.py): a second conversation beside the session shown, begun as a
// copy of its conversation, opened from the head's menu (head-menu.js). It floats over the
// session's view, moved by its head, or is docked beside the chat; at the page's narrow
// width it takes the whole room. It shows only while its session is shown, and whether it
// is shown, docked and where it floats is kept in this browser across a reload. Its
// conversation is a chat (chat.js) of its own id from the moment it began: the history it
// copied is the session's. Send back has its agent write the summary the session gets; the
// close button ends its agent, and a closed side chat stays readable until it is put away.

import { ChatView } from './chat.js';
import { clock, element, iconButton } from './chat-elements.js';
import { icon } from './icons.js';
import { errorText } from './sidebar.js';
import { showToast } from './toast.js';

export const SIDE_CHAT_TOPICS = ['kernel.sideChats.changed'];
const PLACES_KEY = 'qoqpit.sideChats';
const EDGE = 8;
const FULL = '(max-width: 900px)';

// Where each session's side chat is shown in this browser, by the session's id:
// { shown, docked, x, y }, `x` and `y` where it floats inside the session's view.
export function readPlaces(storage) {
  try {
    const places = JSON.parse(storage.getItem(PLACES_KEY) ?? '{}');
    return places !== null && typeof places === 'object' && !Array.isArray(places) ? places : {};
  } catch {
    return {};
  }
}

export function keepPlace(storage, id, change) {
  const places = readPlaces(storage);
  places[id] = { ...places[id], ...change };
  try {
    storage.setItem(PLACES_KEY, JSON.stringify(places));
  } catch {
    // Kept for this drawing only.
  }
}

// The side chat of the session `id` among `sideChats` (`kernel.sideChats.list`): its open
// one, else the one closed last, else null.
export function sideChatOf(sideChats, id) {
  const its = sideChats.filter((each) => each.session === id);
  return its.find((each) => each.chat.state !== 'ended') ?? its.at(-1) ?? null;
}

// What the foot says of Send back, for the side chat beside the session `name`.
export function sendBackLine(sideChat, name) {
  const back = sideChat.sendBack;
  if (back?.state === 'writing') return { text: 'The side chat is writing its summary…', busy: true };
  if (back?.state === 'sent') return { text: `Sent to ${name} at ${clock(back.asked)}. Send back again once more is agreed.`, busy: false };
  if (back?.state === 'failed') return { text: `Nothing was sent: ${back.reason ?? 'the summary failed'}`, busy: false, failed: true };
  return { text: `Send what you agreed to ${name} as one message.`, busy: false };
}

// The corner of a floating window of `width` by `height` put at `x`, `y`, kept whole
// inside `room` ({ width, height }) by EDGE; without a place, at the room's top right.
export function keptInside({ x, y, width, height, room }) {
  const fit = (at, size, space) => Math.max(EDGE, Math.min(at, space - size - EDGE));
  return {
    x: fit(Number.isFinite(x) ? x : room.width - width - 2 * EDGE, width, room.width),
    y: fit(Number.isFinite(y) ? y : 2 * EDGE, height, room.height),
  };
}

// The side chat's conversation: from the moment it began, without the kernel's word to its
// agent (what it is, the summary asked), with its own words in the box.
class SideChatView extends ChatView {
  from() {
    return this.since ? Date.parse(this.since) : -Infinity;
  }

  shown(events) {
    const from = this.from();
    return events.filter((event) => Date.parse(event.at) >= from && !(event.sender?.kind === 'kernel' && event.sender.sideChat));
  }

  draw() {
    const [first] = this.conversation.events;
    this.cut = first !== undefined && Date.parse(first.at) < this.from();
    super.draw();
  }

  drawState() {
    super.drawState();
    if (!this.box.disabled) this.box.placeholder = 'Ask in the side chat';
  }
}

export class SideChatPanel {
  // `nameOf` gives a session's name by its id, `capabilitiesOf` its harness's capabilities;
  // the rest are the chat's (chat.js), `settings` among them for the default answer length.
  constructor({ kernel, root, storage, submissions, nameOf, placeOf, settings = null, capabilitiesOf = () => ({}) }) {
    Object.assign(this, { kernel, storage, nameOf, capabilitiesOf });
    this.sideChats = [];
    this.harnesses = [];
    this.session = null;
    this.workspace = root.querySelector('#workspace');
    this.full = matchMedia(FULL);
    this.build();
    // Its chat is made once a side chat is first shown, so that a page without one has one
    // chat only.
    this.chat = null;
    this.makeChat = () => new SideChatView({ kernel, root: this.body, storage, submissions, nameOf, placeOf, settings });
    kernel.on('kernel.sideChats.changed', (sideChat) => this.changed(sideChat));
    kernel.onReady(({ reload }) => reload && this.load());
    this.full.addEventListener('change', () => this.draw());
    new ResizeObserver(() => this.place()).observe(this.workspace);
  }

  build() {
    this.root = element('aside', 'side-chat');
    this.root.id = 'side-chat';
    this.root.setAttribute('aria-labelledby', 'side-chat-title');
    this.root.hidden = true;
    const head = element('header', 'side-chat-head');
    const title = element('h2', 'side-chat-title');
    title.id = 'side-chat-title';
    this.from = element('span', 'side-chat-from');
    title.append(icon('chat'), element('span', 'side-chat-name', 'Side chat'), this.from);
    this.dock = iconButton('dock', 'Dock beside the chat', () => this.toggleDock());
    this.close = iconButton('close', 'Close the side chat', () => this.closeOrHide());
    head.append(title, this.dock, this.close);
    head.addEventListener('pointerdown', (event) => this.drag(event, head));
    this.body = element('div', 'side-chat-body');
    this.back = element('div', 'side-chat-back');
    this.backText = element('p', 'side-chat-back-text');
    this.backText.setAttribute('role', 'status');
    this.send = element('button', 'small side-chat-send', 'Send back');
    this.send.type = 'button';
    this.send.addEventListener('click', () => this.sendBack());
    this.back.append(icon('undo'), this.backText, this.send);
    this.closed = element('p', 'side-chat-closed');
    this.root.append(head, this.body, this.back, this.closed);
    this.workspace.append(this.root);
  }

  async load() {
    try {
      const { sideChats, harnesses } = await this.kernel.call('kernel.sideChats.list');
      Object.assign(this, { sideChats, harnesses });
    } catch {
      // None shown until the next connection; the menu offers none meanwhile.
      Object.assign(this, { sideChats: [], harnesses: [] });
    }
    this.draw();
  }

  changed(sideChat) {
    const at = this.sideChats.findIndex((each) => each.chat.id === sideChat.chat.id);
    if (at < 0) this.sideChats.push(sideChat);
    else this.sideChats[at] = sideChat;
    if (sideChat.session === this.session?.id) this.draw();
  }

  // Show the side chat of `session`, or none for null or a plain terminal.
  show(session) {
    this.session = session?.plain ? null : session;
    this.draw();
  }

  current() {
    return this.session === null ? null : sideChatOf(this.sideChats, this.session.id);
  }

  // The head menu's items for `session`: Side chat, which opens one or shows the one open,
  // and the closed one to read while none is open.
  items(session) {
    if (session.state === 'ended' || !this.harnesses.includes(session.harness)) return [];
    const side = sideChatOf(this.sideChats, session.id);
    const items = [{ label: 'Side chat', icon: 'chat', action: () => this.open(session) }];
    if (side?.chat.state === 'ended') items.push({ label: 'Read the closed side chat', icon: 'history', action: () => this.reveal(session.id) });
    return items;
  }

  // The message field's plus's row for `session` (compose-plus.js): Create side chat, as the
  // cockpit offers it, while the session can have one and has none open, and not while it
  // waits for an answer.
  offers(session) {
    if (session.state === 'ended' || session.state === 'waiting' || !this.harnesses.includes(session.harness)) return [];
    const side = sideChatOf(this.sideChats, session.id);
    if (side !== null && side.chat.state !== 'ended') return [];
    return [{ label: 'Create side chat', icon: 'side-chat', action: () => this.open(session) }];
  }

  async open(session, then = () => {}) {
    try {
      const sideChat = await this.kernel.call('kernel.sideChats.open', { id: session.id });
      this.changed(sideChat);
      this.reveal(session.id);
      then(sideChat);
    } catch (error) {
      showToast(`No side chat: ${errorText(error)}`);
    }
  }

  reveal(id) {
    keepPlace(this.storage, id, { shown: true });
    this.draw();
    if (this.chat?.box.disabled === false) this.chat.box.focus();
  }

  draw() {
    const side = this.current();
    const kept = this.session === null ? {} : readPlaces(this.storage)[this.session.id] ?? {};
    this.root.hidden = side === null || kept.shown !== true;
    if (this.root.hidden) return;
    const closed = side.chat.state === 'ended';
    const name = this.nameOf(side.session) ?? this.session.name;
    this.root.dataset.docked = String(kept.docked === true);
    this.root.toggleAttribute('data-closed', closed);
    this.from.textContent = `from ${name}${closed ? ' · closed' : ''}`;
    this.dock.replaceChildren(icon(kept.docked ? 'copy' : 'dock'));
    const dockLabel = kept.docked ? 'Undock into a floating window' : 'Dock beside the chat';
    this.dock.title = dockLabel;
    this.dock.setAttribute('aria-label', dockLabel);
    this.dock.hidden = this.full.matches || closed;
    const closeLabel = closed ? 'Put the side chat away' : 'Close the side chat; its agent stops';
    this.close.title = closeLabel;
    this.close.setAttribute('aria-label', closeLabel);
    const line = sendBackLine(side, name);
    this.back.hidden = closed;
    this.backText.textContent = line.text;
    this.backText.classList.toggle('failed', line.failed === true);
    this.send.disabled = line.busy || side.chat.state === 'starting';
    this.closed.hidden = !closed;
    this.closed.replaceChildren(icon('check'), element('strong', '', `Closed at ${clock(side.chat.since)}.`), ' Its agent stopped; the conversation stays readable.');
    this.chat ??= this.makeChat();
    this.chat.since = side.chat.created;
    this.chat.show(side.chat, true, this.capabilitiesOf(side.chat));
    this.place();
  }

  // The floating window where it was put, kept inside the session's view.
  place() {
    if (this.root.hidden || this.root.dataset.docked === 'true' || this.full.matches) {
      this.root.style.removeProperty('left');
      this.root.style.removeProperty('top');
      return;
    }
    const kept = readPlaces(this.storage)[this.session.id] ?? {};
    const room = { width: this.workspace.clientWidth, height: this.workspace.clientHeight };
    const at = keptInside({ ...kept, width: this.root.offsetWidth, height: this.root.offsetHeight, room });
    this.root.style.left = `${at.x}px`;
    this.root.style.top = `${at.y}px`;
  }

  // Move the floating window by its head, never by its buttons.
  drag(event, head) {
    if (event.button !== 0 || event.target.closest('button') || this.root.dataset.docked === 'true' || this.full.matches) return;
    event.preventDefault();
    const start = { x: event.clientX - this.root.offsetLeft, y: event.clientY - this.root.offsetTop };
    const id = this.session.id;
    head.setPointerCapture(event.pointerId);
    const move = (moved) => {
      keepPlace(this.storage, id, { x: moved.clientX - start.x, y: moved.clientY - start.y });
      this.place();
    };
    const end = () => {
      head.removeEventListener('pointermove', move);
      head.removeEventListener('pointerup', end);
      head.removeEventListener('pointercancel', end);
      this.root.classList.remove('dragging');
    };
    this.root.classList.add('dragging');
    head.addEventListener('pointermove', move);
    head.addEventListener('pointerup', end);
    head.addEventListener('pointercancel', end);
  }

  toggleDock() {
    const { id } = this.session;
    keepPlace(this.storage, id, { docked: readPlaces(this.storage)[id]?.docked !== true });
    this.draw();
  }

  // On an open side chat, close it: its agent ends and it stays to read. On a closed one,
  // put it away; the head menu shows it again.
  async closeOrHide() {
    const side = this.current();
    if (side.chat.state === 'ended') {
      keepPlace(this.storage, side.session, { shown: false });
      this.draw();
      return;
    }
    try {
      this.changed(await this.kernel.call('kernel.sideChats.close', { id: side.chat.id }));
    } catch (error) {
      showToast(`The side chat was not closed: ${errorText(error)}`);
    }
  }

  async sendBack() {
    const side = this.current();
    this.send.disabled = true;
    try {
      this.changed(await this.kernel.call('kernel.sideChats.sendBack', { id: side.chat.id }));
    } catch (error) {
      showToast(`Nothing was sent back: ${errorText(error)}`);
      this.draw();
    }
  }

  // Open the side chat of `session` with `text` quoted at the start of its message box, as
  // the selection's bar asks (side-chat-selection.js).
  async quote(session, text) {
    await this.open(session, () => {
      const box = this.chat?.box;
      if (!box || box.disabled) return;
      box.value = `${text}\n\n${box.value}`.trimEnd() + '\n\n';
      box.dispatchEvent(new Event('input'));
      box.focus();
    });
  }
}

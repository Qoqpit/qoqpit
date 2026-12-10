// The voice conversation as the cockpit draws it, its figure: a head with the session's
// name, its menu (Commands, the help on what can be said, voice-help.js), Mute and Close, the orb in the colour and shape of its phase and a bubble with what
// was heard or said, or why listening was refused with Try again, in one of three places
// (voice-start.js): docked at the bottom right of the chat card, floating over it where the
// person drags it by its head, or full, the whole window with the heard words above a large
// orb and a round Mute and End at the bottom, which a telephone always uses. The figure
// floats, so the chat under it keeps its height and its place. Its phase is also in words
// for a screen reader.

import { icon } from './icons.js';
import { Menu } from './menu.js';
import { hint } from './shortcut-keys.js';

const ICONS = { ready: 'mic', listening: 'mic', hearing: 'talk', sending: 'send', thinking: 'more', speaking: 'speak' };
// The room the group needs beside the message field to sit as low as the cockpit's: its
// width, its edge to the card's side and a gap to the field, as chat.css draws them.
const ROOM = 236 + 24 + 8;
const EDGE = 24;
const LOW = 96;
const PHONE = '(max-width: 600px)';
// How far an arrow key moves the floating figure, and with Shift.
const STEP = 16;
const LEAP = 64;

export class VoiceOrb {
  // `press()` is a press on the orb, `mute(muted)` turns the microphone off and on,
  // `leave()` ends the conversation, `retry()` is Try again after a refusal and `moved(spot)`
  // keeps where the floating figure was put and `commands()` shows the help on the spoken
  // commands; the group floats in `foot` beside `compose`.
  constructor({ foot, compose, press, mute, leave, retry = () => {}, moved = () => {}, commands = () => {} }) {
    this.foot = foot;
    this.compose = compose;
    this.mute = mute;
    this.moved = moved;
    this.muted = false;
    this.where = { place: 'docked', spot: null };
    this.group = element('div', 'voice');
    this.group.setAttribute('role', 'group');
    this.group.hidden = true;
    this.name = element('span', 'voice-session');
    const title = element('span', 'voice-name');
    title.append(element('span', 'voice-kind', 'Voice · '), this.name);
    this.grip = button(null, 'voice-grip', () => {});
    label(this.grip, 'Move the conversation');
    this.grip.addEventListener('keydown', (event) => this.nudge(event));
    this.menu = new Menu();
    this.menu.node.classList.add('voice-menu-list');
    const more = button('more', 'icon voice-menu', () => this.menu.show({ anchor: more, label: 'Conversation', items: [
      { label: 'Commands', icon: 'question', description: 'What you can say, in Polish and English', action: commands },
    ] }));
    label(more, 'Conversation menu');
    more.setAttribute('aria-haspopup', 'menu');
    more.setAttribute('aria-expanded', 'false');
    this.muteButton = button('mic-off', 'icon voice-mute', () => this.mute(!this.muted));
    const close = button('close', 'icon voice-close', leave);
    label(close, 'End the conversation', 'talk');
    this.head = element('div', 'voice-head');
    this.head.append(this.grip, title, more, this.muteButton, close);
    this.head.addEventListener('pointerdown', (event) => this.drag(event));
    this.heard = element('p', 'voice-heard');
    this.orb = button(ICONS.ready, 'voice-orb', press);
    this.orb.setAttribute('aria-keyshortcuts', 'Space');
    // The bubble: what was heard or said, else the step in words, and what a tap, Space, a
    // spoken command and Esc do; a full figure shows the words above the orb and always the step under it.
    this.status = element('p', 'voice-status');
    this.said = element('span', 'voice-said');
    this.step = element('span', 'voice-step');
    this.keys = element('span', 'voice-keys');
    this.retry = element('button', 'small voice-retry', 'Try again');
    this.retry.type = 'button';
    this.retry.addEventListener('click', retry);
    this.status.append(this.said, this.step, this.keys, this.retry);
    this.state = element('span', 'visually-hidden voice-state');
    this.state.setAttribute('role', 'status');
    this.callMute = button('mic-off', 'voice-call-mute', () => this.mute(!this.muted));
    const end = button('end-call', 'end', leave);
    label(end, 'End the conversation');
    const calls = element('div', 'voice-buttons');
    calls.append(this.callMute, end);
    this.group.append(this.head, this.heard, this.orb, this.status, this.state, calls);
    foot.append(this.group);
    const sized = new ResizeObserver(() => this.place());
    sized.observe(foot);
    this.phone = matchMedia(PHONE);
    this.phone.addEventListener('change', () => this.place());
    addEventListener('resize', () => this.place());
  }

  // Put the figure in `where` ({ place, spot }), as kept for the session it talks with.
  put(where) {
    this.where = where;
    this.place();
  }

  // Draw `view`, talkView's account of the conversation, or hide the group while `on` is
  // false.
  draw(view, on) {
    const opened = on && this.group.hidden;
    this.group.hidden = !on;
    if (!on) {
      this.menu.close(false);
      return;
    }
    this.muted = view.muted;
    this.group.dataset.phase = view.phase;
    this.group.setAttribute('aria-label', `Voice conversation with ${view.name}`);
    this.name.textContent = view.name;
    this.name.title = view.name;
    this.orb.dataset.phase = view.phase;
    this.orb.replaceChildren(icon(view.icon ?? ICONS[view.phase]));
    label(this.orb, view.press ?? 'Waiting for the answer');
    this.orb.setAttribute('aria-disabled', String(view.press === null));
    this.group.dataset.said = String(view.said !== '');
    this.heard.textContent = view.said;
    this.said.textContent = view.said;
    this.step.textContent = view.status;
    this.drawKeys(view.keys);
    this.retry.hidden = !view.retry;
    this.group.classList.toggle('refused', Boolean(view.retry));
    if (this.state.textContent !== view.state) this.state.textContent = view.state;
    for (const node of [this.muteButton, this.callMute]) {
      node.classList.toggle('on', view.muted);
      node.setAttribute('aria-pressed', String(view.muted));
      label(node, 'Mute');
    }
    this.place();
    // A full figure takes the window: the orb takes the keyboard too.
    if (opened && this.group.dataset.place === 'full') this.orb.focus();
  }

  // The line of keys, “Tap or Space sends · Esc ends”, with Space and Esc in caps.
  drawKeys(line) {
    const parts = line.split(/\b(Space|Esc)\b/);
    this.keys.replaceChildren(...parts.map((part, at) => (at % 2 === 1 ? element('kbd', '', part) : part)));
  }

  get card() {
    return this.foot.parentElement ?? this.foot;
  }

  // Docked, the group sits as low as the cockpit's where the card leaves it room beside the
  // message field, and above the field where it does not; floating, at its kept spot in the
  // card, at first where docked would put it; full on a telephone whatever was chosen.
  place() {
    if (this.group.hidden) return;
    const place = this.phone.matches ? 'full' : this.where.place;
    this.group.dataset.place = place;
    this.grip.hidden = place !== 'floating';
    const room = this.foot.getBoundingClientRect().right - this.compose.getBoundingClientRect().right;
    this.group.classList.toggle('low', room >= ROOM);
    if (place === 'floating') this.float();
    else this.group.style.left = this.group.style.top = '';
  }

  float() {
    const card = this.card.getBoundingClientRect();
    const foot = this.foot.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = this.group;
    const { spot } = this.where;
    const x = spot === null ? card.right - EDGE - width : card.left + spot.x * card.width;
    const y = spot === null ? foot.bottom - LOW - height : card.top + spot.y * card.height;
    const left = Math.max(card.left, Math.min(x, card.right - width));
    const top = Math.max(card.top, Math.min(y, card.bottom - height));
    this.group.style.left = `${left - foot.left}px`;
    this.group.style.top = `${top - foot.top}px`;
  }

  // Put the floating figure's top left corner at (`x`, `y`) of the window, inside the card.
  moveTo(x, y) {
    const card = this.card.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = this.group;
    const left = Math.max(card.left, Math.min(x, card.right - width));
    const top = Math.max(card.top, Math.min(y, card.bottom - height));
    const share = (value) => Math.min(1, Math.max(0, value));
    this.where = { ...this.where, spot: { x: share((left - card.left) / card.width), y: share((top - card.top) / card.height) } };
    this.float();
  }

  // The floating figure follows a pointer pressed on its head, but on its buttons.
  drag(event) {
    const { target } = event;
    if (this.group.dataset.place !== 'floating' || event.button !== 0) return;
    if (target.closest('button') && !target.closest('.voice-grip')) return;
    event.preventDefault();
    const box = this.group.getBoundingClientRect();
    const dx = event.clientX - box.left;
    const dy = event.clientY - box.top;
    this.head.setPointerCapture?.(event.pointerId);
    this.group.classList.add('dragging');
    const move = (moving) => this.moveTo(moving.clientX - dx, moving.clientY - dy);
    const end = () => {
      this.head.removeEventListener('pointermove', move);
      this.head.removeEventListener('pointerup', end);
      this.head.removeEventListener('pointercancel', end);
      this.group.classList.remove('dragging');
      this.moved(this.where.spot);
    };
    this.head.addEventListener('pointermove', move);
    this.head.addEventListener('pointerup', end);
    this.head.addEventListener('pointercancel', end);
  }

  // The arrow keys on the grip move the floating figure, further with Shift.
  nudge(event) {
    const by = event.shiftKey ? LEAP : STEP;
    const [dx, dy] = { ArrowLeft: [-by, 0], ArrowRight: [by, 0], ArrowUp: [0, -by], ArrowDown: [0, by] }[event.key] ?? [];
    if (dx === undefined) return;
    event.preventDefault();
    const box = this.group.getBoundingClientRect();
    this.moveTo(box.left + dx, box.top + dy);
    this.moved(this.where.spot);
  }
}

// A control's name, and its tooltip with the key of the shortcut `keys`, when it has one.
function label(node, text, keys = null) {
  node.setAttribute('aria-label', text);
  hint(node, text, keys);
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(name, className, onClick) {
  const node = element('button', className);
  node.type = 'button';
  if (name !== null) node.append(icon(name));
  node.addEventListener('click', onClick);
  return node;
}

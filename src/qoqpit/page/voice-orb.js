// The voice conversation as the cockpit draws it: on a computer a floating group at the
// bottom right of the chat card, a head with the session's name, Mute and Close, the orb in
// the colour of its phase and a bubble with what was heard or said; on a telephone the
// whole screen, the heard words above a large orb and a round Mute and End at the bottom.
// The group floats, so the chat under it keeps its height and its place.

import { icon } from './icons.js';
import { hint } from './shortcut-keys.js';

const ICONS = { ready: 'mic', listening: 'mic', thinking: 'more', speaking: 'speak' };
// The room the group needs beside the message field to sit as low as the cockpit's: its
// width, its edge to the card's side and a gap to the field, as chat.css draws them.
const ROOM = 236 + 24 + 8;
const PHONE = '(max-width: 600px)';
// The orb's icon while it hears a voice: a sound wave.
const HEARING = 'talk';

export class VoiceOrb {
  // `press()` is a press on the orb, `mute(muted)` turns the microphone off and on and
  // `leave()` ends the conversation; the group floats in `foot` beside `compose`.
  constructor({ foot, compose, press, mute, leave }) {
    this.foot = foot;
    this.compose = compose;
    this.mute = mute;
    this.muted = false;
    this.group = element('div', 'voice');
    this.group.setAttribute('role', 'group');
    this.group.hidden = true;
    this.name = element('span', 'voice-session');
    const title = element('span', 'voice-name');
    title.append(element('span', 'voice-kind', 'Voice · '), this.name);
    this.muteButton = button('mic-off', 'icon voice-mute', () => this.mute(!this.muted));
    const close = button('close', 'icon voice-close', leave);
    label(close, 'End the conversation', 'talk');
    const head = element('div', 'voice-head');
    head.append(title, this.muteButton, close);
    this.heard = element('p', 'voice-heard');
    this.orb = button(ICONS.ready, 'voice-orb', press);
    // The bubble: what was heard or said, else the step in words; a telephone shows the
    // words above the orb and always the step under it.
    this.status = element('p', 'voice-status');
    this.status.setAttribute('role', 'status');
    this.said = element('span', 'voice-said');
    this.step = element('span', 'voice-step');
    this.status.append(this.said, this.step);
    this.callMute = button('mic-off', 'voice-call-mute', () => this.mute(!this.muted));
    const end = button('end-call', 'end', leave);
    label(end, 'End the conversation');
    const calls = element('div', 'voice-buttons');
    calls.append(this.callMute, end);
    this.group.append(head, this.heard, this.orb, this.status, calls);
    this.group.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      leave();
    });
    foot.append(this.group);
    new ResizeObserver(() => this.place()).observe(foot);
  }

  // Draw `view`, talkView's account of the conversation, or hide the group while `on` is false.
  draw(view, on) {
    const opened = on && this.group.hidden;
    this.group.hidden = !on;
    if (!on) return;
    this.muted = view.muted;
    this.group.dataset.phase = view.phase;
    this.group.setAttribute('aria-label', `Voice conversation with ${view.name}`);
    this.name.textContent = view.name;
    this.name.title = view.name;
    this.orb.dataset.phase = view.phase;
    this.orb.replaceChildren(icon(view.said !== '' && view.phase === 'listening' ? HEARING : ICONS[view.phase]));
    label(this.orb, view.press ?? 'Waiting for the answer');
    this.orb.setAttribute('aria-disabled', String(view.press === null));
    this.group.dataset.said = String(view.said !== '');
    this.heard.textContent = view.said;
    this.said.textContent = view.said;
    this.step.textContent = view.status;
    for (const node of [this.muteButton, this.callMute]) {
      node.classList.toggle('on', view.muted);
      node.setAttribute('aria-pressed', String(view.muted));
      label(node, 'Mute');
    }
    this.place();
    // On a telephone the conversation takes the screen: the orb takes the keyboard too.
    if (opened && matchMedia(PHONE).matches) this.orb.focus();
  }

  // The group sits as low as the cockpit's where the card leaves it room beside the message
  // field, and above the field where it does not.
  place() {
    if (this.group.hidden) return;
    const room = this.foot.getBoundingClientRect().right - this.compose.getBoundingClientRect().right;
    this.group.classList.toggle('low', room >= ROOM);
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
  node.append(icon(name));
  node.addEventListener('click', onClick);
  return node;
}

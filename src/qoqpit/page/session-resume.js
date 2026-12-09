// Resuming an interrupted session: Resume in its row and in its chat's card, which starts its agent
// again in its own conversation (`kernel.sessions.resume`), named after the earlier agent once a
// switch to another failed (session-switch.js), off with the kernel's reason when
// it cannot be resumed (`resumeRefused`), and one action above the list for the interrupted
// sessions of a place. The functions above `Resumes` hold its logic and know nothing of the page.

import { icon } from './icons.js';
import { switchFailure } from './session-switch.js';

const RESUMABLE = new Set(['interrupted', 'unknown']);

// Whether the session offers Resume, and why it is off.
export function resumeOf(session) {
  if (session === null || !RESUMABLE.has(session.state)) return null;
  return { refused: session.resumeRefused ?? null };
}

// The places with more than one interrupted session that can be resumed, each with those
// sessions' ids in the list's order.
export function placesToResume(sessions) {
  const places = new Map();
  for (const session of sessions) {
    if (session.state !== 'interrupted' || session.resumeRefused) continue;
    places.set(session.place, [...(places.get(session.place) ?? []), session.id]);
  }
  return [...places].filter(([, ids]) => ids.length > 1).map(([place, ids]) => ({ place, ids }));
}

export class Resumes {
  // `redraw` asks the parts that show Resume to draw it again; `describe` words an error.
  constructor({ kernel, redraw, describe = (error) => error.message }) {
    this.kernel = kernel;
    this.redraw = redraw;
    this.describe = describe;
    this.pending = new Set();
    this.errors = new Map();
    this.places = element('div', 'resume-places');
    this.places.setAttribute('aria-label', 'Interrupted sessions');
    this.chat = null;
  }

  // Resume the sessions one after another, in their order.
  async resume(ids) {
    const waiting = ids.filter((id) => !this.pending.has(id));
    for (const id of waiting) this.pending.add(id);
    this.changed();
    for (const id of waiting) {
      try {
        this.errors.delete(id);
        await this.kernel.call('kernel.sessions.resume', { id });
      } catch (error) {
        this.errors.set(id, this.describe(error));
      } finally {
        this.pending.delete(id);
        this.changed();
      }
    }
  }

  changed() {
    this.redraw();
    this.showChat(this.chatSession ?? null);
  }

  // The row's Resume, or null for a session that offers none.
  button(session, name) {
    const offer = resumeOf(session);
    if (offer === null) return null;
    const label = `Resume ${name}`;
    const button = element('button', 'icon');
    button.type = 'button';
    button.append(icon('play'));
    button.setAttribute('aria-label', label);
    const off = offer.refused !== null || this.pending.has(session.id);
    button.title = offer.refused ? `${label}: not possible, ${offer.refused}` : this.errors.get(session.id) ?? label;
    if (off) button.setAttribute('aria-disabled', 'true');
    button.addEventListener('click', () => off || this.resume([session.id]));
    return button;
  }

  // The places' action above the list, drawn from the sessions and the places' names.
  drawPlaces(sessions, names) {
    this.places.replaceChildren(...placesToResume(sessions).map(({ place, ids }) => {
      const name = names.get(place) ?? place;
      const line = element('p', 'resume-place');
      const text = element('span', 'resume-place-text', `${ids.length} interrupted on ${name}`);
      const button = element('button', 'small ghost', 'Resume all');
      button.type = 'button';
      button.setAttribute('aria-label', `Resume all ${ids.length} interrupted sessions on ${name}`);
      button.disabled = ids.some((id) => this.pending.has(id));
      button.addEventListener('click', () => this.resume(ids));
      line.append(text, button);
      return line;
    }));
    this.places.hidden = this.places.childElementCount === 0;
  }

  // Put Resume into the card of the chat's ended session, `status`, once.
  attachChat(status) {
    this.chat = element('span', 'chat-resume');
    this.chatButton = element('button', 'small primary', 'Resume');
    this.chatButton.type = 'button';
    this.chatButton.addEventListener('click', () => {
      const offer = resumeOf(this.chatSession);
      if (offer && offer.refused === null && !this.pending.has(this.chatSession.id)) this.resume([this.chatSession.id]);
    });
    this.chatText = element('span', 'chat-resume-text');
    this.chat.append(this.chatText, this.chatButton);
    status.append(this.chat);
  }

  // Show the chosen session's Resume in its chat.
  showChat(session) {
    this.chatSession = session;
    if (this.chat === null) return;
    const offer = resumeOf(session);
    this.chat.hidden = offer === null;
    if (offer === null) return;
    const pending = this.pending.has(session.id);
    const text = offer.refused ? `Cannot resume: ${offer.refused}` : this.errors.get(session.id) ?? '';
    if (offer.refused !== null || pending) this.chatButton.setAttribute('aria-disabled', 'true');
    else this.chatButton.removeAttribute('aria-disabled');
    this.chatButton.lastChild.textContent = pending ? 'Resuming…' : switchFailure(session)?.resume ?? 'Resume';
    this.chatButton.title = 'Start the agent again in this conversation';
    this.chatText.textContent = text;
    this.chatText.title = text;
    this.chatText.hidden = text === '';
    this.chatText.setAttribute('role', offer.refused ? 'status' : 'alert');
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.append(document.createTextNode(text));
  return node;
}

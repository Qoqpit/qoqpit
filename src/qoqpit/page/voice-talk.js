// The conversation mode's steps, which know nothing of the page: listening, sending what
// was said once the person pauses, reading the answer, and listening again, with the
// listener and the reader of voice-model.js; reading a note the person asks for, paused
// by their voice and going on or stopping as they say; and muting. A turn's own steps are
// voice-turns.js's, and what the orb shows of it all voice-talk-view.js's.

import { isEcho, listeningError } from './voice-model.js';
import { Turns } from './voice-turns.js';

export const PAUSE = 1200;
export const RESTART = 250;

// The conversation mode with one session: it listens, sends what was heard once the person
// pauses, reads the answer, and listens again. Everything it hears and sends belongs to
// the session it was started with: once it is left, a late result or a late end of a
// reading is ignored. `send(id, text, instruction)` sends through the chat and gives the
// kernel's answer; `options()` gives `{ language, instruction }`; `later` and `cancel`
// keep time, and `onChange` learns of every step. `notes`, when given, are the session's
// notes it may read: `held(session)` and `open(session)`, the notes it holds
// (`{ id, title }`) and the id of the one open beside the chat, and `read(id)`, which
// gives `{ id, title, text }`, the note as speech reads it.
export class Talk extends Turns {
  constructor({ listener, reader, send, options, notes = null, later = (run, delay) => setTimeout(run, delay), cancel = (timer) => clearTimeout(timer), onChange = () => {} }) {
    super();
    Object.assign(this, { listener, reader, send, options, notes, later, cancel, onChange });
    this.session = null;
    this.phase = 'off';
    this.ticket = 0;
    this.ear = 0;
    this.reset();
  }

  reset() {
    this.phrases = [];
    this.partial = '';
    this.pending = null;
    this.last = null;
    this.error = null;
    this.state = null;
    this.handle = null;
    this.pauseTimer = null;
    this.quietTimer = null;
    this.muted = false;
    // The note being read, and the one the person's voice paused, with the piece to go on at.
    this.reading = null;
    this.held = null;
  }

  get on() {
    return this.phase !== 'off';
  }

  get heard() {
    return [...this.phrases, this.partial].map((part) => part.trim()).filter(Boolean).join(' ');
  }

  // Start talking with `session` (`{ id, name, state }`).
  start(session) {
    if (!this.listener.available) return;
    this.leave();
    this.reset();
    this.session = { id: session.id, name: session.name };
    this.state = session.state ?? null;
    this.phase = 'listening';
    this.listen(++this.ticket);
    this.tell();
  }

  leave() {
    if (!this.on) return;
    this.ticket += 1;
    this.phase = 'off';
    this.cancel(this.pauseTimer);
    this.cancel(this.quietTimer);
    const handle = this.handle;
    this.handle = null;
    handle?.stop();
    if (this.reader.key === this.readingKey()) this.reader.stop();
    this.tell();
  }

  readingKey() {
    return this.session === null ? null : `talk:${this.session.id}`;
  }

  // Each listening has its own ear, so that one stopped by Mute says nothing more.
  listen(ticket) {
    const { language } = this.options();
    const ear = ++this.ear;
    const mine = (run) => (...args) => ticket === this.ticket && ear === this.ear && run(...args);
    this.handle = this.listener.start({
      language,
      onPartial: mine((text) => this.heardPartial(text)),
      onPhrase: mine((text) => this.heardPhrase(text)),
      onEnd: mine((error) => this.ended(error, ticket)),
    });
  }

  // Words heard over an answer being read stop the reading, unless they are only the
  // answer itself, heard back through the microphone; over a note they pause it.
  interrupts(text) {
    if (this.phase !== 'speaking' || text.trim() === '') return false;
    if (isEcho(text, this.reader.spoken)) return false;
    if (this.reading !== null) this.hold();
    else this.hush();
    return true;
  }

  heardPartial(text) {
    if (this.phase === 'speaking' && !this.interrupts(text)) return;
    this.partial = text;
    this.waitForPause();
    this.tell();
  }

  heardPhrase(text) {
    if (this.phase === 'speaking' && !this.interrupts(text)) return;
    this.partial = '';
    if (text.trim() !== '') this.phrases.push(text);
    this.waitForPause();
    this.tell();
  }

  waitForPause() {
    this.cancel(this.pauseTimer);
    this.pauseTimer = null;
    if (this.partial.trim() === '' && this.phrases.length > 0) {
      this.pauseTimer = this.later(() => this.paused(), PAUSE);
    }
  }

  ended(error, ticket) {
    this.handle = null;
    if (error !== null && listeningError(error) !== null) {
      this.error = listeningError(error);
      this.leave();
      return;
    }
    if (this.partial.trim() !== '') this.heardPhrase(this.partial);
    this.later(() => ticket === this.ticket && this.handle === null && !this.muted && this.listen(ticket), RESTART);
  }

  // Mute stops listening, and drops what was heard and not yet sent; the turn under way
  // goes on and its answer is read. Unmuted, it listens again.
  mute(muted = true) {
    if (!this.on || muted === this.muted) return;
    this.muted = muted;
    if (muted) {
      this.ear += 1;
      this.cancel(this.pauseTimer);
      this.pauseTimer = null;
      this.phrases = [];
      this.partial = '';
      const handle = this.handle;
      this.handle = null;
      handle?.stop();
    } else if (this.handle === null) {
      this.listen(this.ticket);
    }
    this.tell();
  }

  // A press on the orb, as the cockpit's ball takes a tap: it stops the reading, sends what
  // was heard at once, mutes while nothing was heard, and listens again once muted.
  press() {
    if (this.phase === 'speaking') this.hush();
    else if (this.muted) this.mute(false);
    else if (this.phase !== 'listening') return;
    else if (this.heard === '') this.mute();
    else {
      this.cancel(this.pauseTimer);
      this.paused();
    }
  }

  // The person pressed a key or typed: the reading stops, and listening goes on, or the
  // turn under way is waited for.
  hush() {
    if (this.phase !== 'speaking') return;
    this.reading = null;
    this.held = null;
    this.reader.stop();
    this.rest();
  }

  // Back to the turn under way, whose answer is read once it is there, or to listening.
  rest() {
    this.phase = this.pending === null ? 'listening' : 'answering';
    this.tell();
    this.maybeRead();
  }

  tell() {
    this.onChange(this);
  }
}

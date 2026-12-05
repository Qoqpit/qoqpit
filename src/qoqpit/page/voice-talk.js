// The conversation mode's steps, which know nothing of the page: listening, sending what
// was said once the person pauses, reading the answer, and listening again, with the
// listener and the reader of voice-model.js.

import { QUIET, isEcho, listeningError } from './voice-model.js';

export const PAUSE = 1200;
export const RESTART = 250;

// The conversation mode with one session: it listens, sends what was heard once the person
// pauses, reads the answer, and listens again. Everything it hears and sends belongs to
// the session it was started with: once it is left, a late result or a late end of a
// reading is ignored. `send(id, text, instruction)` sends through the chat and gives the
// kernel's answer; `options()` gives `{ language, instruction }`; `later` and `cancel`
// keep time, and `onChange` learns of every step.
export class Talk {
  constructor({ listener, reader, send, options, later = (run, delay) => setTimeout(run, delay), cancel = (timer) => clearTimeout(timer), onChange = () => {} }) {
    Object.assign(this, { listener, reader, send, options, later, cancel, onChange });
    this.session = null;
    this.phase = 'off';
    this.ticket = 0;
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

  listen(ticket) {
    const { language } = this.options();
    const mine = (run) => (...args) => ticket === this.ticket && run(...args);
    this.handle = this.listener.start({
      language,
      onPartial: mine((text) => this.heardPartial(text)),
      onPhrase: mine((text) => this.heardPhrase(text)),
      onEnd: mine((error) => this.ended(error, ticket)),
    });
  }

  // Words heard over an answer being read stop the reading, unless they are only the
  // answer itself, heard back through the microphone.
  interrupts(text) {
    if (this.phase !== 'speaking' || text.trim() === '') return false;
    if (isEcho(text, this.reader.spoken)) return false;
    this.hush();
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
    this.later(() => ticket === this.ticket && this.handle === null && this.listen(ticket), RESTART);
  }

  // The person paused: what they said goes to the session, exactly as heard, with the
  // instruction for a brief answer after it for the agent alone. Its turn starts at once,
  // so that the conversation's changes that come before the kernel's answer are kept for
  // it; a newer turn takes its place, and its answer is the one read.
  async paused() {
    const text = this.heard;
    this.phrases = [];
    this.partial = '';
    this.pauseTimer = null;
    if (text === '') return;
    const ticket = this.ticket;
    const { id } = this.session;
    const instruction = this.options().instruction?.trim() || null;
    const turn = { id: null, early: [], taken: false, answer: null, worked: false };
    this.pending = turn;
    this.phase = 'sending';
    this.last = { text, delivery: null };
    this.error = null;
    this.tell();
    try {
      const sent = await this.send(id, text, instruction);
      if (ticket !== this.ticket || this.pending !== turn) return;
      this.last = { text, delivery: sent.delivery };
      turn.id = sent.event.id;
      for (const change of turn.early) take(turn, change);
      turn.early = [];
      this.phase = 'answering';
    } catch (error) {
      if (ticket !== this.ticket || this.pending !== turn) return;
      this.pending = null;
      this.error = `Not sent: ${error.reason ?? error.message}`;
      this.phase = 'listening';
    }
    this.tell();
    this.maybeRead();
  }

  // A change of the session's conversation, as `kernel.sessions.chat.changed` gives it;
  // kept for the turn until the kernel has said which message the turn sent.
  changed(change) {
    if (!this.on || change.session !== this.session.id || this.pending === null) return;
    if (this.pending.id === null) this.pending.early.push(change);
    else take(this.pending, change);
    this.maybeRead();
  }

  // The session's state, as the session list gives it.
  stateChanged(session) {
    if (!this.on || session.id !== this.session.id) return;
    this.session.name = session.name;
    this.state = session.state;
    if (session.state === 'ended') {
      this.error = 'The session has ended.';
      this.leave();
      return;
    }
    if (this.pending !== null && session.state === 'working') this.pending.worked = true;
    this.maybeRead();
    this.tell();
  }

  // The answer is read once the agent took the message, answered, and stopped working:
  // at once when it was seen working, otherwise after a quiet while.
  maybeRead() {
    this.cancel(this.quietTimer);
    this.quietTimer = null;
    const { pending } = this;
    if (this.phase !== 'answering' || pending === null || !pending.taken || pending.answer === null) return;
    if (this.state === 'working') return;
    if (pending.worked) this.readAnswer();
    else this.quietTimer = this.later(() => this.readAnswer(), QUIET);
  }

  readAnswer() {
    const ticket = this.ticket;
    const answer = this.pending?.answer;
    if (this.phase !== 'answering' || answer === undefined || answer === null) return;
    this.pending = null;
    this.phase = 'speaking';
    this.reader.read(answer.text, {
      key: this.readingKey(),
      onEnd: () => {
        if (ticket !== this.ticket || this.phase !== 'speaking') return;
        this.phase = 'listening';
        this.tell();
      },
    });
    this.tell();
  }

  // The person pressed a key or typed: the reading stops, and listening goes on.
  hush() {
    if (this.phase !== 'speaking') return;
    this.phase = 'listening';
    this.reader.stop();
    this.tell();
  }

  tell() {
    this.onChange(this);
  }
}

// A turn learns from a change that the agent took its message, and then each answer the
// agent wrote after it; the last one is read.
function take(turn, { event, replaces }) {
  if (replaces === turn.id) turn.taken = true;
  else if (turn.taken && event.kind === 'message' && event.sender.kind === 'agent' && !event.waiting) turn.answer = event;
}

// The line the conversation mode shows, naming the session it talks to.
export function talkLine(talk) {
  const name = talk.session?.name ?? '';
  const steps = {
    listening: talk.heard === '' ? 'Listening…' : `Heard: “${talk.heard}”`,
    sending: `Sending “${talk.last?.text ?? ''}”…`,
    answering: talk.last?.delivery === 'queued' ? 'Sent; queued until the agent is free' : 'Sent; waiting for the answer',
    speaking: 'Reading the answer; speak or press a key to stop it',
  };
  return { title: `Talking with ${name}`, step: steps[talk.phase] ?? '', error: talk.error };
}

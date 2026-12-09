// The conversation mode's steps, which know nothing of the page: listening, sending what
// was said once the person pauses, reading the answer, and listening again, with the
// listener and the reader of voice-model.js; reading a note the person asks for, paused
// by their voice and going on or stopping as they say (voice-notes.js); muting, and what
// the orb shows of it all.

import { QUIET, isEcho, listeningError, pieces, spokenText } from './voice-model.js';
import { chooseNote, followUp, noteAsked } from './voice-notes.js';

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
export class Talk {
  constructor({ listener, reader, send, options, notes = null, later = (run, delay) => setTimeout(run, delay), cancel = (timer) => clearTimeout(timer), onChange = () => {} }) {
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
    if (this.answeredNote(text)) return;
    const note = this.askedNote(text);
    if (note !== null) {
      this.fetchNote(note);
      return;
    }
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
      // Why: a note asked for meanwhile is read first, and the answer after it.
      if (this.phase === 'sending') this.phase = 'answering';
    } catch (error) {
      if (ticket !== this.ticket || this.pending !== turn) return;
      this.pending = null;
      this.error = `Not sent: ${error.reason ?? error.message}`;
      if (this.phase === 'sending') this.phase = 'listening';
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

  // What the person said over a note their voice paused: go on reads it on from the piece
  // it stopped in, stop ends it; anything else ends it too and is a turn of its own.
  answeredNote(text) {
    const { held } = this;
    if (held === null) return false;
    this.held = null;
    const asked = followUp(text);
    if (asked === 'on') this.readNote(held.note, held.at);
    else if (asked === 'stop') this.rest();
    else this.tell();
    return asked !== null;
  }

  // The session's note that `text` asks to be read, by its title or as the one open beside
  // the chat, or null.
  askedNote(text) {
    const asked = this.notes === null ? null : noteAsked(text);
    if (asked === null) return null;
    const { id } = this.session;
    return chooseNote(this.notes.held(id), this.notes.open(id), asked.title);
  }

  // The note asked for is read as the conversation's own speech. A turn under way goes on,
  // and its answer is read after the note.
  async fetchNote(chosen) {
    const ticket = this.ticket;
    this.error = null;
    let note;
    try {
      note = await this.notes.read(chosen.id);
    } catch (error) {
      if (ticket === this.ticket) this.error = `The note could not be read: ${error.reason ?? error.message}`;
      this.tell();
      return;
    }
    if (ticket !== this.ticket) return;
    if (pieces(spokenText(note.text)).length === 0) {
      this.error = `“${note.title}” has nothing to read aloud.`;
      this.tell();
      return;
    }
    this.readNote(note);
  }

  readNote(note, from = 0) {
    const ticket = this.ticket;
    this.reading = note;
    this.held = null;
    this.phase = 'speaking';
    this.reader.read(note.text, {
      key: this.readingKey(),
      subject: { note: note.id },
      from,
      onEnd: () => {
        if (ticket !== this.ticket || this.reading !== note) return;
        this.reading = null;
        if (this.phase === 'speaking') this.rest();
      },
    });
    this.tell();
  }

  // The person spoke over a note: its reading stops at the piece being read, kept to go on
  // from, and what they say is listened to.
  hold() {
    this.held = { note: this.reading, at: this.reader.at };
    this.reading = null;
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

// What the orb shows of the conversation mode: the session's name; the orb's `phase`
// (ready while muted, listening, hearing while words come, sending, thinking while the
// agent works on the turn, speaking); `said`, what was heard or the part being read,
// quoted; `status`, the step in words; `state`, the phase in words for a screen reader;
// what a press on the orb does (`press`, none while it waits); and the error.
export function talkView(talk) {
  const { phase, muted } = talk;
  const quote = (text) => (text === '' ? '' : `“${text}”`);
  const heard = talk.heard;
  const note = talk.reading?.title ?? null;
  const queued = talk.last?.delivery === 'queued';
  const listening = talk.held === null ? 'Listening…' : 'Paused the note. Say “go on” or “stop”';
  const shown = {
    listening: muted
      ? { phase: 'ready', status: 'Muted. Press the ball to talk', press: 'Talk' }
      : { phase: heard === '' ? 'listening' : 'hearing', status: listening, said: quote(heard), press: heard === '' ? 'Pause listening' : 'Send now' },
    sending: { phase: 'sending', status: 'Sending…', said: quote(talk.last?.text ?? '') },
    answering: { phase: 'thinking', status: queued ? 'Queued until the agent is free' : 'Thinking…' },
    speaking: {
      phase: 'speaking',
      status: note === null ? 'Speaking. Speak or press a key to stop' : `Reading “${note}”. Speak to pause it`,
      said: quote(talk.reader.piece ?? ''),
      press: 'Stop reading',
    },
  }[phase] ?? { phase: 'ready', status: '' };
  const states = {
    ready: 'Muted',
    listening: 'Listening',
    hearing: 'Hearing you',
    sending: 'Sending your turn',
    thinking: queued ? 'Your turn waits until the agent is free' : 'The agent is working',
    speaking: note === null ? 'Speaking the answer' : `Reading the note “${note}”`,
  };
  const state = phase === 'off' ? '' : states[shown.phase];
  return { name: talk.session?.name ?? '', said: '', press: null, muted, ...shown, state, error: talk.error };
}

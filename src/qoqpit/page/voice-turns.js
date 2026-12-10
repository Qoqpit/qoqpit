// A turn of the conversation mode, which knows nothing of the page: what the person said
// sent to the session, with the quote of a passage they chose to talk about, the changes of
// its conversation and the session's state followed until the answer is there, and the
// answer read; and reading a note the person asks for, paused by their voice and going on or
// stopping as they say (voice-notes.js). Talk (voice-talk.js) carries these steps, with its
// phase and its tones, its listening and its reader.

import { quotedMessage } from './quote-draft.js';
import { QUIET, pieces, spokenText } from './voice-model.js';
import {
  beginProgress,
  progressChanged,
  progressCompacting,
  stopProgress,
} from './voice-progress.js';
import { chooseNote, followUp, noteAsked } from './voice-notes.js';

// The steps of a turn, which Talk extends with listening, muting and the orb's press.
export class Turns {
  // The person ended their turn: what they said goes to the session, exactly as heard, as
  // the comment of the turn's quote when it has one, with the instruction for a brief answer
  // after it for the agent alone. Its turn starts at once, so that the conversation's changes
  // that come before the kernel's answer are kept for it; a newer turn takes its place, and
  // its answer is the one read.
  async paused() {
    const said = this.heard;
    this.cancel(this.pauseTimer);
    this.phrases = [];
    this.partial = '';
    this.pauseTimer = null;
    this.pause = null;
    if (said === '') return;
    if (this.answeredNote(said)) return;
    const note = this.askedNote(said);
    if (note !== null) {
      this.fetchNote(note);
      return;
    }
    const { quote } = this;
    this.quote = null;
    const text = quote === null ? said : quotedMessage([{ ...quote, comment: said }]);
    const ticket = this.ticket;
    const { id } = this.session;
    const instruction = this.options().instruction?.trim() || null;
    const turn = { id: null, early: [], taken: false, answer: null, worked: false };
    this.pending = turn;
    this.move('sending');
    stopProgress(this);
    beginProgress(this, said);
    this.last = { text: said, delivery: null };
    this.error = null;
    this.tell();
    try {
      const sent = await this.send(id, text, instruction);
      if (ticket !== this.ticket || this.pending !== turn) return;
      this.last = { text: said, delivery: sent.delivery };
      this.notice = null;
      turn.id = sent.event.id;
      // Why: a note asked for meanwhile is read first, and the answer after it.
      if (this.phase === 'sending') this.move(this.open ? 'listening' : 'answering');
      const early = turn.early;
      turn.early = [];
      for (const change of early) {
        take(turn, change);
        progressChanged(this, turn, change);
      }
    } catch (error) {
      if (ticket !== this.ticket || this.pending !== turn) return;
      this.pending = null;
      stopProgress(this);
      this.error = `Not sent: ${error.reason ?? error.message}`;
      if (this.phase === 'sending') this.move(this.idle());
    }
    this.tell();
    this.maybeRead();
  }

  // A change of the session's conversation, as `kernel.sessions.chat.changed` gives it;
  // kept for the turn until the kernel has said which message the turn sent.
  changed(change) {
    if (!this.on || change.session !== this.session.id || this.pending === null) return;
    if (this.pending.id === null) {
      this.pending.early.push(change);
    } else {
      take(this.pending, change);
      progressChanged(this, this.pending, change);
    }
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
    if (this.pending !== null && session.state === 'working') {
      this.pending.worked = true;
      this.progress?.start();
    }
    if (session.state === 'working') progressCompacting(this, session);
    else if (this.pending !== null && this.pending.answer !== null) {
      stopProgress(this);
    }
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
    stopProgress(this);
    if (this.progress?.covers(answer.text)) {
      this.move(this.idle());
      this.tell();
      return;
    }
    this.move('speaking');
    this.reader.read(answer.text, {
      key: this.readingKey(),
      onEnd: () => {
        if (ticket !== this.ticket || this.phase !== 'speaking') return;
        this.move(this.idle());
        this.tell();
      },
    });
    this.tell();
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
    this.move('speaking');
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

  // The person spoke over a note, or pressed for a turn of Manual: its reading stops at the
  // piece being read, kept to go on from, and what they say is listened to.
  hold() {
    this.held = { note: this.reading, at: this.reader.at };
    this.reading = null;
    this.move(this.idle());
    this.reader.stop();
    this.tell();
  }
}

// A turn learns from a change that the agent took its message, and then each answer the
// agent wrote after it; the last one is read.
function take(turn, { event, replaces }) {
  if (replaces === turn.id) turn.taken = true;
  else if (turn.taken && event.kind === 'message' && event.sender.kind === 'agent' && !event.waiting) turn.answer = event;
}

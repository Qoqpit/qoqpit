// The conversation mode's steps, which know nothing of the page: listening by itself (Auto)
// or for a turn the person opens and sends (Manual), sending what was said, with the quote
// of a passage the person chose to talk about, the spoken commands of voice-commands.js,
// reading the answer, and listening again, with the listener and the reader of
// voice-model.js; reading a note the person asks for, paused by their voice and going on or
// stopping as they say; what the conversation says while the agent works
// (voice-progress.js); muting; and a tone for each step the person hears. A turn's own steps
// are voice-turns.js's, and what the orb shows of it all voice-talk-view.js's.

import { commandOf } from './voice-commands.js';
import { isEcho, listeningError } from './voice-model.js';
import { Progress, progressEcho, progressReady, speakProgress, stopProgress } from './voice-progress.js';
import { Turns } from './voice-turns.js';

// The pause that ends a turn in Auto while the settings give none, in milliseconds.
export const PAUSE = 2000;
export const RESTART = 250;
export const MODES = ['manual', 'auto'];

// The conversation mode with one session. In Auto it listens the whole time and sends what
// was heard once the person pauses or says the command to send; in Manual a tap or Space
// opens the person's turn and the next one, or the command to send, sends it. It reads the
// answer, and listens again. Everything it hears and sends belongs to the session it was
// started with: once it is left, a late result or a late end of a reading is ignored. A turn
// may carry a quote, once, in the form of quote-draft.js (`about`). `send(id, text,
// instruction)` sends through the chat and gives the kernel's answer, `stop(id)` stops the
// agent and `tone(kind)` marks a step with its tone; `options()` gives `{ language,
// instruction, mode, pause, progress, progressEvery }`, the pause and the interval in
// seconds; `later` and `cancel` keep time, and
// `onChange` learns of every step. `notes`, when given, are the session's notes it
// may read: `held(session)` and `open(session)`, the notes it holds (`{ id, title }`) and the
// id of the one open beside the chat, and `read(id)`, which gives `{ id, title, text }`, the
// note as speech reads it.
export class Talk extends Turns {
  constructor({ listener, reader, send, stop = async () => {}, tone = () => {}, options, notes = null, later = (run, delay) => setTimeout(run, delay), cancel = (timer) => clearTimeout(timer), onChange = () => {} }) {
    super();
    Object.assign(this, { listener, reader, send, stop, tone, options, notes, later, cancel, onChange });
    this.session = null;
    this.phase = 'off';
    this.mode = 'auto';
    this.ticket = 0;
    this.ear = 0;
    this.progress = new Progress({
      options: () => this.options(),
      ready: () => progressReady(this),
      say: (line) => speakProgress(this, line),
      later: this.later,
      cancel: this.cancel,
    });
    this.reset();
  }

  reset() {
    this.phrases = [];
    this.partial = '';
    this.pending = null;
    this.last = null;
    this.error = null;
    // The listening error that ended the conversation, as the browser named it.
    this.failure = null;
    // The passage the next turn carries as its quote, `{ text, source }`, and whether the
    // browser has opened the microphone.
    this.quote = null;
    this.microphone = false;
    // What was heard last and what was done with it, for a command and a word taken for one.
    this.notice = null;
    this.state = null;
    this.handle = null;
    // Whether speech is heard that the listener has not yet written down, which Auto's pause
    // waits for, and whether a turn of Manual waits for its last words to be written down.
    this.writing = false;
    this.finishing = false;
    // Whether a turn of Manual is open, and the pause of Auto's turn under way.
    this.open = false;
    this.pause = null;
    this.pauseTimer = null;
    this.quietTimer = null;
    this.muted = false;
    // The note being read, and the one the person's voice paused, with the piece to go on at;
    // and whether the person's voice has just stopped the answer being read.
    this.reading = null;
    this.held = null;
    this.hushed = false;
    // The progress said while the agent works, the line read now and the microphone's late
    // echo of it, with the line last said shown in the orb.
    this.progress?.stop();
    this.progressSaid = null;
    this.progressReading = false;
    this.echoLine = null;
    this.echoTimer = null;
  }

  get on() {
    return this.phase !== 'off';
  }

  get heard() {
    return [...this.phrases, this.partial].map((part) => part.trim()).filter(Boolean).join(' ');
  }

  // Whether the agent works on a turn: its session says so, or a turn sent awaits its answer.
  get busy() {
    return this.state === 'working' || this.phase === 'sending' || this.phase === 'answering';
  }

  // The setting turned progress off: a line being read stops now.
  endProgress() {
    stopProgress(this);
  }

  // Start talking with `session` (`{ id, name, state }`), listening in `mode`, else in the
  // one the settings give.
  start(session, mode = null) {
    if (!this.listener.available) return;
    this.leave();
    this.reset();
    const chosen = mode ?? this.options().mode;
    this.mode = MODES.includes(chosen) ? chosen : 'auto';
    this.session = { id: session.id, name: session.name };
    this.state = session.state ?? null;
    this.ticket += 1;
    if (this.mode === 'auto') {
      this.move('listening');
      this.listen();
    } else {
      this.move('ready');
    }
    this.tell();
  }

  leave() {
    if (!this.on) return;
    this.ticket += 1;
    this.phase = 'off';
    this.open = false;
    this.quote = null;
    this.cancel(this.pauseTimer);
    this.cancel(this.quietTimer);
    stopProgress(this);
    const handle = this.handle;
    this.handle = null;
    handle?.stop();
    if (this.reader.key === this.readingKey()) this.reader.stop();
    this.tell();
  }

  readingKey() {
    return this.session === null ? null : `talk:${this.session.id}`;
  }

  // Each step the person hears has its tone: listening starts, the turn is sent, the
  // answer begins.
  move(phase) {
    const before = this.phase;
    this.phase = phase;
    if (phase === before) return;
    if (phase === 'listening' && !this.muted) this.tone('listen');
    else if (phase === 'sending') this.tone('sent');
    else if (phase === 'speaking') this.tone('answer');
  }

  // Where the mode rests between turns: listening in Auto and in an open turn, else ready.
  idle() {
    return this.mode === 'auto' || this.open ? 'listening' : 'ready';
  }

  // Each listening has its own ear, so that one stopped by Mute or by the end of a turn says
  // nothing more.
  listen() {
    const { ticket } = this;
    const ear = ++this.ear;
    const { language } = this.options();
    const mine = (run) => (...args) => ticket === this.ticket && ear === this.ear && run(...args);
    this.handle = this.listener.start({
      language,
      onPartial: mine((text) => this.heardPartial(text)),
      onPhrase: mine((text) => this.heardPhrase(text)),
      onEnd: mine((error) => this.ended(error)),
      onBusy: mine((busy) => this.busyWriting(busy)),
      onStart: mine(() => {
        this.microphone = true;
        this.tell();
      }),
    });
  }

  // The listener hears speech it has not written down yet, or has written it all down.
  busyWriting(busy) {
    if (busy === this.writing) return;
    this.writing = busy;
    if (busy) {
      this.cancel(this.pauseTimer);
      this.pauseTimer = null;
    } else {
      this.waitForPause();
    }
    this.tell();
  }

  // The person's next turn is about `text`, a passage they selected (`source` naming where
  // it comes from, or null for the chat): the turn carries it as its quote, once, and
  // listening starts now, as a press opens a turn in Manual and unmutes in Auto; a reading
  // stops.
  about(text, source = null) {
    if (!this.on) return;
    this.quote = { text, source };
    this.error = null;
    this.notice = null;
    if (this.mode === 'manual' && !this.open) {
      this.turn();
    } else {
      if (this.muted) this.mute(false);
      if (this.phase === 'speaking') this.hush();
    }
    this.tell();
  }

  // The quote taken away before the person spoke: the next turn goes without it.
  dropQuote() {
    if (this.quote === null) return;
    this.quote = null;
    this.tell();
  }

  // Listening stops at the end of a turn of Manual.
  closeTurn() {
    this.open = false;
    this.writing = false;
    this.finishing = false;
    this.ear += 1;
    const handle = this.handle;
    this.handle = null;
    handle?.stop();
  }

  // A tap or Space in Manual: it opens the person's turn, and the next one sends it; a
  // reading stops first, a note's at the piece it was in, kept to go on from.
  turn() {
    if (!this.on || this.finishing) return;
    if (this.muted) this.mute(false);
    if (this.phase === 'speaking' && this.reading !== null) this.hold();
    else if (this.phase === 'speaking') this.hush();
    if (!this.open) {
      this.open = true;
      this.notice = null;
      this.move('listening');
      this.listen();
      this.tell();
      return;
    }
    if (typeof this.handle?.finish === 'function') {
      this.finishTurn();
      return;
    }
    this.closeTurn();
    this.turnClosed();
  }

  // A turn of Manual closed while its listener writes recordings down: its last words are
  // waited for, then it goes as any turn closed.
  finishTurn() {
    const { ticket, ear, handle } = this;
    this.open = false;
    this.handle = null;
    this.finishing = true;
    this.writing = true;
    this.tell();
    handle.finish().then(() => {
      if (ticket !== this.ticket || ear !== this.ear) return;
      this.finishing = false;
      this.writing = false;
      this.ear += 1;
      this.turnClosed();
    });
  }

  turnClosed() {
    if (this.heard !== '') {
      this.paused();
      return;
    }
    // Nothing heard: nothing is sent, and the quote of the turn goes, as in the Ona cockpit.
    this.quote = null;
    this.move(this.pending === null ? 'ready' : 'answering');
    this.tell();
    this.maybeRead();
  }

  // Words heard over an answer being read stop the reading, unless they are only the
  // answer itself, heard back through the microphone; over a note they pause it.
  interrupts(text) {
    if (this.phase !== 'speaking' || text.trim() === '') return false;
    if (isEcho(text, this.reader.spoken)) return false;
    if (this.reading !== null) this.hold();
    else {
      this.hush();
      this.hushed = true;
    }
    return true;
  }

  heardPartial(text) {
    if (this.phase === 'speaking' && !this.interrupts(text)) return;
    if (progressEcho(this, text)) return;
    this.partial = text;
    if (text.trim() !== '') {
      this.notice = null;
      this.microphone = true;
    }
    this.waitForPause();
    this.tell();
  }

  heardPhrase(text) {
    if (this.phase === 'speaking' && !this.interrupts(text)) return;
    if (progressEcho(this, text)) return;
    this.partial = '';
    const command = commandOf(text, this.held !== null);
    if (command !== null) {
      this.command(command, text.trim());
      this.hushed = false;
      return;
    }
    this.hushed = false;
    if (text.trim() !== '') {
      this.phrases.push(text);
      this.notice = null;
      this.microphone = true;
    }
    this.waitForPause();
    this.tell();
  }

  // A spoken command acts at once and is never sent; the line says what was heard and what
  // was done with it, so that a command taken by mistake is seen.
  command(id, said) {
    this.cancel(this.pauseTimer);
    this.pauseTimer = null;
    const words = this.phrases.length > 0;
    if (id === 'on') {
      const { note, at } = this.held;
      this.notice = { said, did: `reading “${note.title}” on` };
      this.phrases = [];
      if (this.open) this.closeTurn();
      this.readNote(note, at);
      return;
    }
    if (id === 'send') {
      this.notice = { said, did: words ? 'sending your turn' : 'nothing to send' };
      if (words) {
        if (this.open) this.closeTurn();
        this.paused();
        return;
      }
    } else if (id === 'add') {
      this.notice = { said, did: this.busy ? 'what you say next joins the queue' : 'the agent is not working; what you say next is sent' };
    } else {
      this.notice = { said, did: this.halt() };
    }
    this.waitForPause();
    this.tell();
  }

  // Stop what is happening: the note the voice paused, the answer it stopped, or the agent.
  halt() {
    if (this.held !== null) {
      this.held = null;
      this.rest();
      return 'stopped reading the note';
    }
    if (this.hushed) return 'stopped reading the answer';
    if (!this.busy) return 'nothing to stop';
    this.stopAgent();
    return 'stopping the agent; what you say next is the new message';
  }

  // The agent stops at once; the answer to the turn it worked on is not read.
  stopAgent() {
    const { id } = this.session;
    this.pending = null;
    stopProgress(this);
    this.cancel(this.quietTimer);
    this.quietTimer = null;
    if (this.phase === 'sending' || this.phase === 'answering') this.move(this.idle());
    const ticket = this.ticket;
    Promise.resolve(this.stop(id)).catch((error) => {
      if (ticket !== this.ticket) return;
      this.error = `Not stopped: ${error.reason ?? error.message}`;
      this.tell();
    });
  }

  waitForPause() {
    this.cancel(this.pauseTimer);
    this.pauseTimer = null;
    if (this.mode !== 'auto' || this.writing || this.partial.trim() !== '' || this.phrases.length === 0) return;
    this.pause ??= this.pauseFor();
    this.pauseTimer = this.later(() => this.paused(), this.pause);
  }

  // The pause that ends a turn in Auto, in milliseconds: the one set when the turn's first
  // words came, so that a change applies from the next turn.
  pauseFor() {
    const seconds = Number(this.options().pause);
    return seconds > 0 ? seconds * 1000 : PAUSE;
  }

  ended(error) {
    this.handle = null;
    if (error !== null && listeningError(error) !== null) {
      this.error = listeningError(error);
      this.failure = error;
      this.leave();
      return;
    }
    if (this.partial.trim() !== '') this.heardPhrase(this.partial);
    const { ticket, ear } = this;
    const again = () => ticket === this.ticket && ear === this.ear && this.handle === null && !this.muted && this.idle() === 'listening';
    this.later(() => again() && this.listen(), RESTART);
  }

  // Mute stops listening, and drops what was heard and not yet sent, closing a turn of
  // Manual; the turn under way goes on and its answer is read. Unmuted, it listens again
  // where the mode listens between turns.
  mute(muted = true) {
    if (!this.on || muted === this.muted) return;
    this.muted = muted;
    if (muted) {
      this.cancel(this.pauseTimer);
      this.pauseTimer = null;
      this.pause = null;
      this.phrases = [];
      this.partial = '';
      this.closeTurn();
      if (this.phase === 'listening') this.move(this.pending === null ? this.idle() : 'answering');
    } else if (this.handle === null && this.idle() === 'listening') {
      this.listen();
    }
    this.tell();
  }

  // A press on the orb, as the cockpit's ball takes a tap: in Manual it is the turn's key;
  // in Auto it stops the reading, sends what was heard at once, mutes while nothing was
  // heard, and listens again once muted.
  press() {
    if (this.mode === 'manual') this.turn();
    else if (this.phase === 'speaking') this.hush();
    else if (this.muted) this.mute(false);
    else if (this.heard !== '' && (this.phase === 'listening' || this.phase === 'answering')) this.paused();
    else if (this.phase === 'listening') this.mute();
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

  // Back to the turn under way, whose answer is read once it is there and no turn of Manual
  // is open, or to where the mode rests between turns.
  rest() {
    this.move(this.pending === null || this.open ? this.idle() : 'answering');
    this.tell();
    this.maybeRead();
  }

  tell() {
    this.onChange(this);
  }
}

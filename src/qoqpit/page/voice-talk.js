// The conversation mode's steps, which know nothing of the page: listening by itself (Auto)
// or for a turn the person opens and sends (Manual), sending what was said, the spoken
// commands of Auto, reading the answer, and listening again, with the listener and the
// reader of voice-model.js.

import { QUIET, base, isEcho, listeningError } from './voice-model.js';

// The pause that ends a turn in Auto while the settings give none, in milliseconds.
export const PAUSE = 2000;
export const RESTART = 250;
export const MODES = ['manual', 'auto'];

// The spoken commands of Auto, each recognised only as the whole of a phrase heard, in
// Polish or in English, and never sent to the agent.
export const COMMANDS = [
  {
    id: 'send',
    label: 'Send the turn now',
    description: 'Sends what you said without waiting for the pause.',
    words: { pl: 'Koniec przekazu', en: 'Over' },
  },
  {
    id: 'add',
    label: 'Add to the queue',
    description: 'While the agent works, what you say next waits until it is done.',
    words: { pl: 'Dodaj jeszcze', en: 'Add more' },
  },
  {
    id: 'stop',
    label: 'Stop the agent',
    description: 'Stops the agent; what you say next is the new message.',
    words: { pl: 'Zatrzymaj przetwarzanie', en: 'Stop processing' },
  },
];

const bare = (text) => String(text).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();

// The command a phrase is, or null: its words and nothing more, whatever their case and
// punctuation. Inside a longer sentence they are only words.
export function commandOf(text) {
  const said = bare(text);
  return COMMANDS.find((command) => Object.values(command.words).some((words) => bare(words) === said))?.id ?? null;
}

// A command's words in the language listened in: Polish, or else English.
export function commandWords(id, language) {
  const { words } = COMMANDS.find((command) => command.id === id);
  return words[base(language)] ?? words.en;
}

// The conversation mode with one session. In Auto it listens the whole time and sends what
// was heard once the person pauses or says the command to send; in Manual a tap or Space
// opens the person's turn and the next one sends it. It reads the answer, and listens again.
// Everything it hears and sends belongs to the session it was started with: once it is left,
// a late result or a late end of a reading is ignored. `send(id, text, instruction)` sends
// through the chat and gives the kernel's answer, `stop(id)` stops the agent, `tone(kind)`
// marks a step with its tone; `options()` gives `{ language, instruction, mode, pause }`,
// the pause in seconds; `later` and `cancel` keep time, and `onChange` learns of every step.
export class Talk {
  constructor({ listener, reader, send, stop = async () => {}, tone = () => {}, options, later = (run, delay) => setTimeout(run, delay), cancel = (timer) => clearTimeout(timer), onChange = () => {} }) {
    Object.assign(this, { listener, reader, send, stop, tone, options, later, cancel, onChange });
    this.session = null;
    this.phase = 'off';
    this.mode = 'auto';
    this.ticket = 0;
    this.round = 0;
    this.reset();
  }

  reset() {
    this.phrases = [];
    this.partial = '';
    this.pending = null;
    this.last = null;
    this.error = null;
    this.notice = null;
    this.state = null;
    this.handle = null;
    this.open = false;
    this.pause = null;
    this.pauseTimer = null;
    this.quietTimer = null;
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

  // Each step the person hears has its tone: listening starts, the turn is sent, the
  // answer begins.
  move(phase) {
    const before = this.phase;
    this.phase = phase;
    if (phase === before) return;
    if (phase === 'listening') this.tone('listen');
    else if (phase === 'sending') this.tone('sent');
    else if (phase === 'speaking') this.tone('answer');
  }

  // Where the mode rests between turns: listening in Auto and in an open turn, else ready.
  rest() {
    return this.mode === 'auto' || this.open ? 'listening' : 'ready';
  }

  listen() {
    const { ticket } = this;
    const round = ++this.round;
    const { language } = this.options();
    const mine = (run) => (...args) => ticket === this.ticket && round === this.round && run(...args);
    this.handle = this.listener.start({
      language,
      onPartial: mine((text) => this.heardPartial(text)),
      onPhrase: mine((text) => this.heardPhrase(text)),
      onEnd: mine((error) => this.ended(error)),
    });
  }

  // A tap or Space: in Manual it opens the person's turn, and the next one sends it; in
  // Auto it sends what was heard without waiting for the pause.
  turn() {
    if (!this.on) return;
    if (this.mode === 'auto') {
      if (this.heard !== '') this.paused();
      return;
    }
    if (this.phase === 'speaking') this.hush();
    if (!this.open) {
      this.open = true;
      this.notice = null;
      this.move('listening');
      this.listen();
      this.tell();
      return;
    }
    this.open = false;
    this.round += 1;
    const handle = this.handle;
    this.handle = null;
    handle?.stop();
    if (this.heard !== '') {
      this.paused();
      return;
    }
    this.move(this.pending === null ? 'ready' : 'answering');
    this.tell();
    this.maybeRead();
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
    if (text.trim() !== '') this.notice = null;
    this.waitForPause();
    this.tell();
  }

  heardPhrase(text) {
    if (this.phase === 'speaking' && !this.interrupts(text)) return;
    this.partial = '';
    const command = commandOf(text);
    if (command !== null && this.mode === 'auto') {
      this.command(command, text.trim());
      return;
    }
    if (command !== null) {
      this.notice = { said: text.trim(), did: 'commands act in Auto; not sent' };
      this.tell();
      return;
    }
    if (text.trim() !== '') {
      this.phrases.push(text);
      this.notice = null;
    }
    this.waitForPause();
    this.tell();
  }

  // A spoken command acts at once and is never sent; the line says what was heard and
  // what was done with it, so that a command taken by mistake is seen.
  command(id, said) {
    this.cancel(this.pauseTimer);
    this.pauseTimer = null;
    const words = this.phrases.length > 0;
    const did = {
      send: words ? 'sending your turn' : 'nothing to send',
      add: this.busy ? 'what you say next joins the queue' : 'the agent is not working; what you say next is sent',
      stop: this.busy ? 'stopping the agent; what you say next is the new message' : 'the agent is not working; nothing to stop',
    }[id];
    this.notice = { said, did };
    if (id === 'send' && words) {
      this.paused();
      return;
    }
    if (id === 'stop' && this.busy) this.stopAgent();
    this.waitForPause();
    this.tell();
  }

  // The agent stops at once; the answer to the turn it worked on is not read.
  stopAgent() {
    const { id } = this.session;
    this.pending = null;
    this.cancel(this.quietTimer);
    this.quietTimer = null;
    if (this.phase === 'sending' || this.phase === 'answering') this.move(this.rest());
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
    if (this.mode !== 'auto' || this.partial.trim() !== '' || this.phrases.length === 0) return;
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
      this.leave();
      return;
    }
    if (this.partial.trim() !== '') this.heardPhrase(this.partial);
    const { ticket, round } = this;
    const again = () => ticket === this.ticket && round === this.round && this.handle === null && this.rest() === 'listening';
    this.later(() => again() && this.listen(), RESTART);
  }

  // The person ended their turn: what they said goes to the session, exactly as heard, with
  // the instruction for a brief answer after it for the agent alone. Its turn starts at
  // once, so that the conversation's changes that come before the kernel's answer are kept
  // for it; a newer turn takes its place, and its answer is the one read.
  async paused() {
    const text = this.heard;
    this.cancel(this.pauseTimer);
    this.phrases = [];
    this.partial = '';
    this.pauseTimer = null;
    this.pause = null;
    if (text === '') return;
    const ticket = this.ticket;
    const { id } = this.session;
    const instruction = this.options().instruction?.trim() || null;
    const turn = { id: null, early: [], taken: false, answer: null, worked: false };
    this.pending = turn;
    this.move('sending');
    this.last = { text, delivery: null };
    this.error = null;
    this.tell();
    try {
      const sent = await this.send(id, text, instruction);
      if (ticket !== this.ticket || this.pending !== turn) return;
      this.last = { text, delivery: sent.delivery };
      this.notice = null;
      turn.id = sent.event.id;
      for (const change of turn.early) take(turn, change);
      turn.early = [];
      this.move(this.open ? 'listening' : 'answering');
    } catch (error) {
      if (ticket !== this.ticket || this.pending !== turn) return;
      this.pending = null;
      this.error = `Not sent: ${error.reason ?? error.message}`;
      this.move(this.rest());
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
    this.move('speaking');
    this.reader.read(answer.text, {
      key: this.readingKey(),
      onEnd: () => {
        if (ticket !== this.ticket || this.phase !== 'speaking') return;
        this.move(this.rest());
        this.tell();
      },
    });
    this.tell();
  }

  // The person pressed a key or typed: the reading stops, and listening goes on.
  hush() {
    if (this.phase !== 'speaking') return;
    this.move(this.rest());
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

const seconds = (ms) => `${Number((ms / 1000).toFixed(1))} s`;

// The line the conversation mode shows, naming the session it talks to: what it heard and
// what it did with it, and under it the way of listening with its keys and commands.
export function talkLine(talk) {
  const name = talk.session?.name ?? '';
  const notice = talk.notice === null ? null : `Heard “${talk.notice.said}” · ${talk.notice.did}`;
  const heard = talk.heard === '' ? null : `Heard: “${talk.heard}”`;
  const sent = talk.last?.delivery === 'queued' ? 'Sent; queued until the agent is free' : 'Sent; waiting for the answer';
  const steps = {
    ready: notice ?? 'Ready',
    listening: heard ?? notice ?? 'Listening…',
    sending: notice ?? `Sending “${talk.last?.text ?? ''}”…`,
    answering: heard ?? notice ?? sent,
    speaking: 'Reading the answer; speak or press a key to stop it',
  };
  return { title: `Talking with ${name}`, step: steps[talk.phase] ?? '', keys: keysLine(talk), error: talk.error };
}

function keysLine(talk) {
  if (!talk.on) return '';
  if (talk.mode === 'manual') return `Manual · Space ${talk.open ? 'sends your turn' : 'starts your turn'} · Esc ends`;
  const { language } = talk.options();
  if (talk.phase === 'speaking') return 'Auto · Esc ends';
  if (talk.busy && talk.heard === '') {
    return `Auto · say “${commandWords('add', language)}” or “${commandWords('stop', language)}” · Esc ends`;
  }
  return `Auto · say “${commandWords('send', language)}” or pause ${seconds(talk.pause ?? talk.pauseFor())} · Esc ends`;
}

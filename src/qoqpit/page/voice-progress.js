// What the conversation says while the agent works on a message said aloud, which knows
// nothing of the page: a short acknowledgement at the agent's first step, then a line of
// progress at the interval the settings give, taken from what the agent itself wrote since
// the last one, and with nothing new that it still works, at most every second interval; a
// compaction said when it starts. A line is short, in the language of the conversation,
// leaves code and addresses out, and never repeats the previous one. It is made from the
// conversation's own text here in the page, with no extra model call. The line is read
// through the conversation's reader (voice-model.js) and the listener's echo of it is
// dropped as an answer's echo is, so progress is never taken for the person's words. Talk
// (voice-talk.js) carries these steps; voice-turns.js gives it the turn's events.

import { base, isEcho, languageOf, progressLine, spokenText } from './voice-model.js';

// The interval while the settings give none, in seconds, as the Ona cockpit has it.
export const EVERY = 45;
// How long after a line is read the microphone's late echo of it is still dropped, in ms.
const ECHO = 3000;

const ACK = {
  pl: ['Dobrze, już sprawdzam.', 'Okej, biorę się do tego.'],
  en: ['Okay, let me check that.', "Right, I'm on it."],
};
const STILL = {
  pl: ['Nadal nad tym pracuję.', 'Wciąż nad tym pracuję.', 'Pracuję dalej.'],
  en: ["I'm still working on it.", 'Still working on it.', 'Carrying on with it.'],
};
const COMPACT = {
  pl: [
    'Chwileczkę, skracam historię rozmowy. Odpowiem, gdy będzie gotowa.',
    'Jeszcze chwila, porządkuję rozmowę. Zaraz odpowiem.',
  ],
  en: [
    'One moment, the agent is shortening the conversation history. I will answer when it is ready.',
    'Just a moment, I am tidying up the conversation. I will answer right after.',
  ],
};

// A turn's progress: what was said, what the agent wrote since, and when the next line is
// due. `options()` gives `{ progress, progressEvery }`, `ready()` whether the conversation
// may speak now, `say(line)` speaks one, and `later` and `cancel` keep time.
export class Progress {
  constructor({ options, ready, say, later, cancel }) {
    Object.assign(this, { options, ready, say, later, cancel });
    this.timer = null;
    this.reset();
  }

  reset() {
    this.active = false;
    this.language = 'en';
    this.acknowledged = false;
    this.said = '';
    this.empty = 0;
    this.text = null;
    this.buffer = null;
    this.queued = null;
    this.compacted = null;
    this.acks = 0;
    this.stills = 0;
    this.compactions = 0;
    this.lines = [];
  }

  get enabled() {
    return this.options().progress !== false;
  }

  get interval() {
    const seconds = Number(this.options().progressEvery);
    return (seconds > 0 ? seconds : EVERY) * 1000;
  }

  // A turn begins, in `language`, the conversation's.
  begin(language) {
    this.stop();
    this.reset();
    this.active = true;
    this.language = base(language) === 'pl' ? 'pl' : 'en';
  }

  stop() {
    this.cancel(this.timer);
    this.timer = null;
    this.active = false;
    this.queued = null;
    this.text = null;
    this.buffer = null;
  }

  // The agent started its first step: the acknowledgement, once, and the first interval.
  step() {
    if (!this.active || !this.enabled || this.acknowledged) return null;
    this.acknowledged = true;
    this.schedule();
    const lines = ACK[this.language];
    const line = lines[this.acks++ % lines.length];
    this.said = line;
    return line;
  }

  // The interval alone, without the acknowledgement; for the first `working` state and
  // when progress was stopped and resumed (waiting → working).
  start() {
    if (!this.enabled) return;
    if (!this.active) this.active = true;
    if (this.timer === null) this.schedule();
  }

  // What the agent wrote since the last line, kept in a buffer until a tool shows it is
  // still working, so the final answer is never read twice; whether earlier words of the
  // agent were kept, which shows it went on after them.
  note(text) {
    if (!this.active || !this.enabled) return false;
    const before = this.buffer !== null;
    const said = String(text ?? '').trim();
    if (said !== '') this.buffer = said;
    return before;
  }

  // A tool came after agent text: the buffered words are now the progress line.
  useText() {
    if (this.buffer !== null) {
      this.text = this.buffer;
      this.buffer = null;
    }
  }

  // A compaction started, marked by `since`; the line once for each compaction.
  compaction(since) {
    if (!this.active || !this.enabled) return null;
    const mark = since ?? true;
    if (mark === this.compacted) return null;
    this.compacted = mark;
    this.empty = 0;
    this.schedule();
    const lines = COMPACT[this.language];
    let line = lines[this.compactions++ % lines.length];
    if (line === this.said) line = lines[this.compactions++ % lines.length];
    this.said = line;
    return line;
  }

  // An interval elapsed: the line to say, or null, and the next interval.
  due() {
    this.timer = null;
    if (!this.active) return null;
    if (!this.enabled) {
      this.stop();
      return null;
    }
    if (!this.ready()) {
      this.schedule();
      return null;
    }
    const line = this.queued ?? this.nextLine();
    this.queued = null;
    this.schedule();
    if (line !== null) this.said = line;
    return line;
  }

  // The newest agent words, else that it still works at most every second interval.
  nextLine() {
    const text = this.text;
    this.text = null;
    if (text !== null) {
      const line = progressLine(text, this.language);
      if (line !== '' && line !== this.said) {
        this.empty = 0;
        return line;
      }
    }
    if (this.empty >= 1) {
      this.empty = 0;
      return this.stillLine();
    }
    this.empty += 1;
    return null;
  }

  // A line that the agent still works, never the one just said.
  stillLine() {
    const lines = STILL[this.language];
    let line = lines[this.stills++ % lines.length];
    if (line === this.said) line = lines[this.stills++ % lines.length];
    return line;
  }

  // A line read to its end in this turn.
  heard(line) {
    this.lines.push(line);
  }

  // Whether `text`, the agent's answer, was read whole as a line of this turn.
  covers(text) {
    const line = progressLine(text, this.language);
    return line !== '' && this.lines.includes(line) && isEcho(spokenText(text, this.language), line);
  }

  // A line that could not be said now, kept for the next interval.
  queue(line) {
    if (this.active) this.queued = line;
  }

  schedule() {
    this.cancel(this.timer);
    this.timer = null;
    if (!this.active || !this.enabled) return;
    this.timer = this.later(() => {
      const line = this.due();
      if (line !== null) this.say(line);
    }, this.interval);
  }
}

// A turn begins for Talk: the progress follows the person's words' language.
export function beginProgress(talk, said) {
  talk.progress?.begin(languageOf(said, talk.options().language));
}

// Whether a line may be spoken now: the agent works on the turn, nobody speaks, and
// nothing else is read.
export function progressReady(talk) {
  return Boolean(talk.on) && talk.phase === 'answering' && talk.pending !== null
    && !talk.progressReading && !talk.reader.reading && talk.heard === '' && !talk.writing;
}

// Speak a line as the conversation's own speech, shown in the orb; one that cannot be said
// now is skipped, never queued, so the step's acknowledgement is never late.
export function speakProgress(talk, line) {
  if (!talk.on || !talk.progress) return;
  if (!progressReady(talk)) return;
  const ticket = talk.ticket;
  talk.progressSaid = line;
  talk.echoLine = line;
  talk.progressReading = true;
  talk.reader.read(line, {
    key: talk.readingKey(),
    onEnd: (done) => {
      if (ticket !== talk.ticket) return;
      if (done) talk.progress?.heard(line);
      talk.progressReading = false;
      talk.cancel(talk.echoTimer);
      talk.echoTimer = talk.later(() => { talk.echoLine = null; }, ECHO);
      talk.tell();
    },
  });
  talk.tell();
}

// Whether words heard are the progress line coming back through the microphone, while it is
// read or just after; the person's words stop the line and are theirs.
export function progressEcho(talk, text) {
  if (text.trim() === '') return false;
  const spoken = talk.progressReading ? talk.reader.spoken : talk.echoLine;
  if (spoken && isEcho(text, spoken)) return true;
  if (talk.progressReading) hushProgress(talk);
  return false;
}

export function hushProgress(talk) {
  if (!talk.progressReading) return;
  talk.progressReading = false;
  talk.reader.stop();
}

// The turn is over: no more lines, and the line being read stops.
export function stopProgress(talk) {
  talk.progress?.stop();
  talk.progressSaid = null;
  hushProgress(talk);
  talk.echoLine = null;
  talk.cancel(talk.echoTimer);
  talk.echoTimer = null;
}

// An event of the turn: the agent's first step, which is acknowledged, and what it wrote
// since the last line, shown only after the next tool confirms it is still working. Words
// alone are acknowledged once the agent writes again, so the answer itself never is.
export function progressChanged(talk, turn, change) {
  if (talk.pending !== turn || !turn.taken || !talk.progress) return;
  const { event } = change;
  if (event.kind === 'tool') {
    talk.progress.useText();
    const line = talk.progress.step();
    if (line !== null) speakProgress(talk, line);
  } else if (event.kind === 'message' && event.sender.kind === 'agent' && !event.waiting) {
    if (!talk.progress.note(event.text)) return;
    const line = talk.progress.step();
    if (line !== null) speakProgress(talk, line);
  }
}

// A compaction of the conversation, said when it starts, once for each.
export function progressCompacting(talk, session) {
  const compacting = session.work?.compacting ?? null;
  if (compacting === null || talk.pending === null || !talk.progress) return;
  const line = talk.progress.compaction(compacting.since ?? compacting.trigger ?? true);
  if (line !== null) speakProgress(talk, line);
}

// Dictation into the message field, for voice-view.js: what is heard appears in it as it
// arrives, after what it held, and stays there for the person to send or correct; nothing is
// sent by itself. While it listens, the field's row shows a meter of the sound it hears and
// the time it has listened.

import { dictated, listeningError } from './voice-model.js';

// The meter's bars, each a share of the level it shows.
const LEVEL = [0.35, 0.6, 0.95, 0.55, 0.8, 0.3, 0.7, 1, 0.45, 0.75];

export class Dictation {
  // `listener` listens in the language `language()` gives; `later(run, delay)` waits; `node`
  // is the meter and the time, for the field's row.
  constructor({ listener, language, later }) {
    this.listener = listener;
    this.language = language;
    this.later = later;
    this.current = null;
    this.ticket = 0;
    this.node = element('span', 'dictation');
    this.node.hidden = true;
    this.meter = element('span', 'voice-level');
    this.meter.setAttribute('aria-hidden', 'true');
    this.meter.append(...LEVEL.map(() => element('i', '')));
    this.clock = element('b', 'dictation-time', '0:00');
    this.node.append(this.meter, this.clock, element('span', 'dictation-words', 'Listening…'));
  }

  get on() {
    return this.current !== null;
  }

  // Dictate into `box`; `ended(problem)` is told when listening ends by itself, with what
  // went wrong in words, or null.
  start(box, ended) {
    const ticket = ++this.ticket;
    const mine = (run) => (...args) => ticket === this.ticket && run(...args);
    const current = { before: box.value, phrases: [], partial: '', handle: null };
    const fill = () => {
      box.value = dictated(current.before, current.phrases, current.partial);
      box.dispatchEvent(new Event('input'));
    };
    this.current = current;
    current.handle = this.listener.start({
      language: this.language(),
      onPartial: mine((text) => { current.partial = text; fill(); }),
      onPhrase: mine((text) => { current.phrases.push(text); current.partial = ''; fill(); }),
      onLevel: mine((level) => this.drawLevel(level)),
      onEnd: mine((error) => {
        this.current = null;
        this.ticket += 1;
        ended(listeningError(error));
      }),
    });
    current.started = Date.now();
    this.tick(ticket);
    this.drawLevel(0);
  }

  // Stop dictating; false when it was not.
  stop() {
    if (this.current === null) return false;
    const { handle } = this.current;
    this.current = null;
    this.ticket += 1;
    handle?.stop();
    return true;
  }

  // The time dictation has listened, told again each second while it listens.
  tick(ticket) {
    if (ticket !== this.ticket || this.current === null) return;
    const seconds = Math.floor((Date.now() - this.current.started) / 1000);
    this.clock.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
    this.later(() => this.tick(ticket), 1000);
  }

  // The meter's bars for a sound `level` from 0 (silence, a low ripple) to 1.
  drawLevel(level) {
    const loud = Math.min(1, Math.max(0, level));
    [...this.meter.children].forEach((bar, at) => {
      bar.style.height = `${Math.round(3 + LEVEL[at] * (3 + 10 * loud))}px`;
    });
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

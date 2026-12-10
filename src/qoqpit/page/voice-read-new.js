// New answers read aloud by themselves, a switch of each session's chat: off for a new
// session, turned on and off for that session alone in the message field's menu where the
// answer length is (answer-length.js), and kept in this browser (`qoqpit.readAloud`). While
// it is on, a quiet mark in the field's row says so, and a press on it turns it off. An
// answer is read once its turn is over, never during a voice conversation, and only while
// the switch is still on when it is read; turning it off stops an answer read by itself.
// The answer's own Read aloud button stays either way.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { hint } from './shortcut-keys.js';
import { QUIET } from './voice-model.js';

const KEPT = 'qoqpit.readAloud';
const LABEL = 'Read new answers aloud';

// The sessions whose new answers are read aloud, as kept: their ids.
export function readAloudSessions(text) {
  try {
    const ids = JSON.parse(text ?? '[]');
    return Array.isArray(ids) ? ids.filter((id) => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

// The ids kept with the session `id` turned on or off.
export function withReadAloud(ids, id, on) {
  const others = ids.filter((each) => each !== id);
  return on ? [...others, id] : others;
}

export class ReadNew {
  // `reader` reads aloud (voice-model.js), `allowed()` says whether the voice is on and can
  // read, `talking()` whether a voice conversation is on, which reads its own answers.
  constructor({ storage, reader, allowed, talking, later, cancel }) {
    Object.assign(this, { storage, reader, allowed, talking, later, cancel });
    this.session = null;
    this.fresh = null;
    this.worked = false;
    this.quiet = null;
    this.auto = null;
    this.mark = null;
  }

  on(id) {
    return id !== null && readAloudSessions(this.storage.getItem(KEPT)).includes(id);
  }

  set(id, on) {
    this.storage.setItem(KEPT, JSON.stringify(withReadAloud(readAloudSessions(this.storage.getItem(KEPT)), id, on)));
    this.changed();
  }

  // Put the quiet mark among the field's `tools` and the switch into the menu of `length`.
  attach({ tools, length }) {
    this.mark = element('button', 'icon compose-read-aloud');
    this.mark.type = 'button';
    this.mark.append(icon('speak'));
    const words = `${LABEL}: on. Turn off`;
    this.mark.setAttribute('aria-label', words);
    hint(this.mark, words);
    this.mark.addEventListener('click', () => this.session && this.set(this.session.id, false));
    tools.append(this.mark);
    if (length) length.extra = (close) => (this.session === null ? [] : [{ line: true }, { node: this.row(close) }]);
    this.draw();
  }

  // The menu's switch: a row checked while new answers are read aloud.
  row(close) {
    const { id } = this.session;
    const on = this.on(id);
    const row = element('button', 'menu-row two read-aloud-row');
    row.type = 'button';
    row.setAttribute('role', 'menuitemcheckbox');
    row.setAttribute('aria-checked', String(on));
    const words = element('span', 'menu-label', LABEL);
    words.append(element('span', 'muted', 'For this session, in this browser'));
    row.append(icon('speak'), words);
    if (on) {
      const check = icon('check');
      check.classList.add('menu-check');
      row.append(check);
    }
    row.addEventListener('click', () => {
      close();
      this.set(id, !on);
    });
    return row;
  }

  draw() {
    if (this.mark === null) return;
    this.mark.hidden = !(this.allowed() && this.on(this.session?.id ?? null));
  }

  // The chat shows `session`, or none: an answer waiting for another one is forgotten.
  show(session) {
    if ((session?.id ?? null) !== (this.session?.id ?? null)) {
      this.forget();
      this.auto = null;
    }
    this.session = session;
    this.draw();
  }

  reads() {
    return this.allowed() && this.on(this.session?.id ?? null);
  }

  // A message of the shown session's conversation: an agent's new answer waits to be read.
  answered(event) {
    if (event.kind !== 'message' || event.sender.kind !== 'agent' || event.waiting || this.talking() || !this.reads()) return;
    this.fresh = event;
    this.maybeRead();
  }

  stateChanged(session) {
    this.session = session;
    if (session.state === 'working') this.worked = true;
    this.maybeRead();
  }

  // A new answer is read once the turn is over, and only while it is still chosen then.
  maybeRead() {
    this.cancel(this.quiet);
    this.quiet = null;
    if (this.fresh === null || this.talking() || this.session?.state === 'working') return;
    const read = () => {
      const answer = this.fresh;
      this.fresh = null;
      this.worked = false;
      if (answer === null || !this.reads() || this.talking()) return;
      this.auto = answer.id;
      this.reader.read(answer.text, { key: answer.id });
    };
    if (this.worked) read();
    else this.quiet = this.later(read, QUIET);
  }

  // The switch or a setting changed: once answers are no longer read, an answer waiting is
  // forgotten, so that it is not read when they are again, and one read by itself stops.
  changed() {
    if (!this.reads()) {
      this.forget();
      if (this.auto !== null && this.reader.key === this.auto) this.reader.stop();
    }
    this.draw();
  }

  forget() {
    this.cancel(this.quiet);
    this.quiet = null;
    this.fresh = null;
    this.worked = false;
  }
}

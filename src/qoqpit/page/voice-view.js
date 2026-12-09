// Voice in the chat: a microphone in the message field's row that dictates into it, with a
// meter of the sound it hears and the time it has listened, a control on
// each answer that reads it aloud, new answers read by themselves when the person chose
// so, and the conversation mode with the session shown, named the whole time, started from
// a small window that chooses Manual or Auto listening, ended by Esc, with Space for the
// turn in Manual. Reading stops when the person speaks, types or presses a key; listening
// stops when the mode is left, the session or the view changes, or the page is hidden. The
// logic is in voice-model.js and voice-talk.js, listening and speaking behind interfaces.

import { icon } from './icons.js';
import { hint } from './shortcut-keys.js';
import { QUIET, Reader, dictated, listeningError, readVoices } from './voice-model.js';
import { TalkStart } from './voice-start.js';
import { MODES, PAUSE, Talk, talkLine } from './voice-talk.js';

// The meter's bars, each a share of the level it shows.
const LEVEL = [0.35, 0.6, 0.95, 0.55, 0.8, 0.3, 0.7, 1, 0.45, 0.75];
const DEFAULTS = {
  'kernel.voice': true,
  'kernel.voiceReadNew': false,
  'kernel.voiceRate': 1,
  'kernel.voiceBrief': '',
  'kernel.voiceListening': '',
  'kernel.voices': '{}',
  'kernel.voiceMode': 'auto',
  'kernel.voicePause': PAUSE / 1000,
  'kernel.voiceTones': true,
};

// The values the voice follows, from the settings as the kernel told them, the defaults
// until then, and the browser's language for listening while none is chosen.
export function voiceOptions(get, browserLanguage) {
  const value = (key) => get(key)?.value ?? DEFAULTS[key];
  return {
    on: value('kernel.voice'),
    readNew: value('kernel.voiceReadNew'),
    rate: value('kernel.voiceRate'),
    instruction: value('kernel.voiceBrief'),
    language: value('kernel.voiceListening') || browserLanguage || 'en-US',
    chosen: readVoices(value('kernel.voices')),
    mode: MODES.includes(value('kernel.voiceMode')) ? value('kernel.voiceMode') : DEFAULTS['kernel.voiceMode'],
    pause: value('kernel.voicePause'),
    tones: value('kernel.voiceTones'),
  };
}

export class VoiceView {
  // `send(id, text, instruction)` sends a message through the chat and gives the kernel's
  // answer, `stop(id)` stops the session's agent, `tones` plays the conversation's tones
  // (`play(kind)`); `scope` is the document whose keys and visibility the voice follows.
  constructor({ store, listener, speaker, send, stop = async () => {}, tones = null, scope = document, language = navigator.language, later, cancel }) {
    this.store = store;
    this.listener = listener;
    this.speaker = speaker;
    this.tones = tones;
    this.scope = scope;
    this.browserLanguage = language;
    this.session = null;
    this.visible = false;
    this.dictation = null;
    this.ticket = 0;
    this.fresh = null;
    this.worked = false;
    this.quiet = null;
    this.auto = null;
    this.problem = null;
    this.later = later ?? ((run, delay) => setTimeout(run, delay));
    this.cancel = cancel ?? ((timer) => clearTimeout(timer));
    const options = () => {
      const { rate, chosen, language: listening } = this.options();
      return { rate, chosen, fallback: listening };
    };
    this.reader = new Reader({ speaker, options });
    this.reader.onChange(() => this.drawReading());
    this.talk = new Talk({
      listener,
      reader: this.reader,
      send,
      stop,
      tone: (kind) => this.options().tones && this.tones?.play(kind),
      options: () => this.options(),
      later: this.later,
      cancel: this.cancel,
      onChange: () => this.drawTalk(),
    });
    scope.addEventListener('keydown', (event) => this.talkKey(event), true);
    scope.addEventListener('keydown', () => this.hush(), true);
    scope.addEventListener('visibilitychange', () => scope.hidden && this.quietDown());
    store.onChange(() => this.settingsChanged());
  }

  options() {
    return voiceOptions((key) => this.store.get(key), this.browserLanguage);
  }

  // Put the controls into the chat: the conversation mode and the microphone at the end of
  // the message field's `tools`, and the mode's line in `foot` before the field.
  attach({ tools, box, foot, before }) {
    this.box = box;
    this.mic = button('mic', 'Dictate', () => this.toggleDictation());
    this.mic.classList.add('voice-mic');
    this.talkButton = button('talk', 'Talk to this session', () => this.chooseTalk());
    this.talkButton.classList.add('voice-talk-button');
    this.talkButton.setAttribute('aria-haspopup', 'dialog');
    this.listening = element('span', 'dictation');
    this.listening.hidden = true;
    this.meter = element('span', 'voice-level');
    this.meter.setAttribute('aria-hidden', 'true');
    this.meter.append(...LEVEL.map(() => element('i', '')));
    this.clock = element('b', 'dictation-time', '0:00');
    this.listening.append(this.meter, this.clock, element('span', 'dictation-words', 'Listening…'));
    tools.append(this.talkButton, this.mic, this.listening);
    this.line = element('div', 'voice-line');
    this.line.setAttribute('role', 'status');
    this.lineTitle = element('strong', 'voice-title');
    this.lineStep = element('span', 'voice-step');
    this.lineKeys = element('span', 'voice-keys');
    this.turnButton = element('button', 'small voice-turn', 'Speak');
    this.turnButton.type = 'button';
    this.turnButton.setAttribute('aria-keyshortcuts', 'Space');
    this.turnButton.addEventListener('click', () => this.talk.turn());
    this.leaveButton = element('button', 'small ghost voice-leave', 'Stop talking');
    this.leaveButton.type = 'button';
    this.leaveButton.title = 'Stop talking (Esc)';
    this.leaveButton.setAttribute('aria-keyshortcuts', 'Escape');
    this.leaveButton.addEventListener('click', () => this.talk.leave());
    this.line.append(this.lineTitle, this.lineStep, this.turnButton, this.leaveButton, this.lineKeys);
    this.starter = new TalkStart({ parent: foot, anchor: this.talkButton, above: before, start: (mode) => this.startTalk(mode) });
    this.note = element('p', 'voice-note');
    this.note.setAttribute('role', 'alert');
    foot.insertBefore(this.note, before);
    foot.insertBefore(this.line, before);
    box.addEventListener('input', (event) => event.isTrusted && this.typed());
    this.draw();
  }

  // The read-aloud control of an answer, in its foot.
  decorate(foot, event) {
    const read = button('speak', 'Read aloud', () => this.toggleReading(event));
    read.classList.add('voice-read');
    read.dataset.read = event.id;
    read.hidden = !this.offers().read;
    foot.append(read);
    // The last answer's control names the reading key, once the chat has drawn it.
    if (!this.relabelling) queueMicrotask(() => { this.relabelling = false; this.drawReading(); });
    this.relabelling = true;
  }

  // The chat shows `session`, or none; `visible` says whether the chat is on the screen.
  // Listening for another session, or for a chat no longer shown, stops at once.
  show(session, visible) {
    const id = session?.id ?? null;
    if (id !== (this.session?.id ?? null) || !visible) {
      this.starter?.close(false);
      this.stopDictation();
      this.talk.leave();
      this.problem = null;
      this.talk.error = null;
      if (id !== (this.session?.id ?? null)) {
        this.reader.stop();
        this.fresh = null;
        this.worked = false;
      }
    }
    this.session = session;
    this.visible = visible;
    if (session !== null) this.stateChanged(session);
    this.draw();
  }

  // A change of the shown session's conversation, as the kernel published it.
  changed(change) {
    if (change.session !== this.session?.id) return;
    this.talk.changed(change);
    const { event } = change;
    if (event.kind === 'message' && event.sender.kind === 'agent' && !event.waiting && !this.talk.on && this.readsNew()) {
      this.fresh = event;
      this.maybeReadNew();
    }
  }

  stateChanged(session) {
    if (session.id !== this.session?.id) return;
    this.session = session;
    this.talk.stateChanged(session);
    if (session.state === 'working') this.worked = true;
    this.maybeReadNew();
  }

  readsNew() {
    const { on, readNew } = this.options();
    return on && readNew && this.speaker.available;
  }

  // A new answer is read by itself, when the person chose so, once the turn is over, and
  // only while they still choose so when it is read.
  maybeReadNew() {
    this.cancel(this.quiet);
    this.quiet = null;
    if (this.fresh === null || this.talk.on || this.session?.state === 'working') return;
    const read = () => {
      const answer = this.fresh;
      this.fresh = null;
      this.worked = false;
      if (answer === null || !this.readsNew() || this.talk.on) return;
      this.auto = answer.id;
      this.reader.read(answer.text, { key: answer.id });
    };
    if (this.worked) read();
    else this.quiet = this.later(read, QUIET);
  }

  offers() {
    const { on } = this.options();
    return { read: on && this.speaker.available, listen: on && this.listener.available };
  }

  // A setting changed: what it no longer allows stops at once. An answer waiting to be
  // read by itself is forgotten, so that it is not read when the setting is on again.
  settingsChanged() {
    if (!this.readsNew()) {
      this.cancel(this.quiet);
      this.quiet = null;
      this.fresh = null;
      this.worked = false;
      if (this.auto !== null && this.reader.key === this.auto) this.reader.stop();
    }
    if (!this.offers().listen) {
      this.starter?.close(false);
      this.stopDictation();
      this.talk.leave();
    }
    if (!this.offers().read) this.reader.stop();
    this.draw();
  }

  toggleReading(event) {
    if (this.reader.key === event.id) this.reader.stop();
    else this.reader.read(event.text, { key: event.id });
  }

  // The conversation's button: it ends the conversation, or opens the window that starts
  // one, where the way of listening can be changed for it; a reading stops there, as it
  // does when a conversation starts.
  chooseTalk() {
    if (this.talk.on) {
      this.talk.leave();
    } else if (this.starter.shown) {
      this.starter.close();
    } else if (this.canTalk()) {
      this.reader.stop();
      this.starter.open({ name: this.session.name, ...this.options() });
    }
  }

  // The conversation's key: it ends the conversation, or starts one as the settings say.
  toggleTalk() {
    if (this.talk.on) this.talk.leave();
    else this.startTalk(null);
  }

  canTalk() {
    return this.session !== null && this.visible && this.session.state !== 'ended';
  }

  startTalk(mode) {
    this.starter?.close(false);
    if (!this.canTalk()) return;
    this.stopDictation();
    this.reader.stop();
    this.problem = null;
    this.talk.start(this.session, mode);
  }

  // While talking, Esc ends the conversation and Space is the turn's key, as the line says;
  // not with a window or a menu open, nor in a field where they type, but for Esc in the
  // message box, which would otherwise stop the agent.
  talkKey(event) {
    if (!this.talk.on || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing) return;
    const escape = event.code === 'Escape';
    if (!escape && event.code !== 'Space') return;
    const { target } = event;
    if (this.scope.querySelector('dialog[open]') !== null || target.closest?.('[role="menu"], [role="dialog"]')) return;
    if (typing(target) && !(escape && target === this.box)) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.repeat) return;
    if (escape) this.talk.leave();
    else this.talk.turn();
  }

  // Dictate into the box: what is heard appears in it as it arrives, after what it held,
  // and stays there for the person to send or correct. Nothing is sent by itself.
  toggleDictation() {
    if (this.dictation !== null) {
      this.stopDictation();
      return;
    }
    if (this.session === null || !this.offers().listen || this.box.disabled) return;
    this.reader.stop();
    const ticket = ++this.ticket;
    const mine = (run) => (...args) => ticket === this.ticket && run(...args);
    const dictation = { before: this.box.value, phrases: [], partial: '', handle: null };
    const fill = () => {
      this.box.value = dictated(dictation.before, dictation.phrases, dictation.partial);
      this.box.dispatchEvent(new Event('input'));
    };
    this.dictation = dictation;
    this.problem = null;
    dictation.handle = this.listener.start({
      language: this.options().language,
      onPartial: mine((text) => { dictation.partial = text; fill(); }),
      onPhrase: mine((text) => { dictation.phrases.push(text); dictation.partial = ''; fill(); }),
      onLevel: mine((level) => this.drawLevel(level)),
      onEnd: mine((error) => {
        this.problem = listeningError(error);
        this.dictation = null;
        this.ticket += 1;
        this.draw();
      }),
    });
    dictation.started = Date.now();
    this.tick(ticket);
    this.drawLevel(0);
    this.draw();
  }

  // The time dictation has listened, told again each second while it listens.
  tick(ticket) {
    if (ticket !== this.ticket || this.dictation === null) return;
    const seconds = Math.floor((Date.now() - this.dictation.started) / 1000);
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

  stopDictation() {
    if (this.dictation === null) return;
    const { handle } = this.dictation;
    this.dictation = null;
    this.ticket += 1;
    handle?.stop();
    this.draw();
  }

  // The person typed in the box: reading stops, and so does dictation, whose words would
  // otherwise overwrite theirs.
  typed() {
    this.hush();
    this.stopDictation();
  }

  // A key pressed anywhere stops the reading; the conversation mode listens on.
  hush() {
    if (this.talk.phase === 'speaking') this.talk.hush();
    else this.reader.stop();
  }

  quietDown() {
    this.stopDictation();
    this.talk.leave();
  }

  draw() {
    if (this.mic === undefined) return;
    const { read, listen } = this.offers();
    const usable = listen && this.session !== null && this.session.state !== 'ended';
    this.mic.hidden = !listen || this.talk.on;
    this.mic.disabled = !usable;
    this.mic.classList.toggle('on', this.dictation !== null);
    this.listening.hidden = this.dictation === null;
    this.mic.setAttribute('aria-pressed', String(this.dictation !== null));
    label(this.mic, this.dictation === null ? 'Dictate' : 'Stop dictating', 'dictate');
    this.talkButton.hidden = !listen || !read;
    this.talkButton.disabled = !usable;
    for (const node of this.box.closest('.chat-view')?.querySelectorAll('.voice-read') ?? []) node.hidden = !read;
    this.drawTalk();
    this.drawReading();
  }

  drawTalk() {
    if (this.line === undefined) return;
    const line = talkLine(this.talk);
    const on = this.talk.on;
    this.line.hidden = !on;
    this.line.dataset.phase = this.talk.phase;
    this.lineTitle.textContent = line.title;
    this.lineStep.textContent = line.step;
    this.lineKeys.textContent = line.keys;
    this.line.dataset.mode = this.talk.mode;
    this.turnButton.hidden = !on || this.talk.mode !== 'manual';
    this.turnButton.textContent = this.talk.open ? 'Send' : 'Speak';
    this.turnButton.title = `${this.talk.open ? 'Send your turn' : 'Start your turn'} (Space)`;
    const problem = line.error ?? this.problem;
    this.note.hidden = problem === null;
    this.note.textContent = problem ?? '';
    this.talkButton.classList.toggle('on', on);
    this.talkButton.setAttribute('aria-pressed', String(on));
    label(this.talkButton, on ? 'Stop talking' : 'Talk to this session', 'talk');
    this.mic.hidden = !this.offers().listen || on;
  }

  drawReading() {
    if (this.box === undefined) return;
    const root = this.box.closest('.chat-view') ?? this.scope;
    const nodes = [...root.querySelectorAll('.voice-read')];
    for (const node of nodes) {
      const on = this.reader.key === node.dataset.read;
      node.classList.toggle('on', on);
      node.replaceChildren(icon(on ? 'stop' : 'speak'));
      label(node, on ? 'Stop reading' : 'Read aloud', node === nodes.at(-1) ? 'read' : null);
    }
  }
}

// A control's name, and its tooltip with the key of the shortcut `keys`, when it has one.
function label(node, text, keys = null) {
  node.setAttribute('aria-label', text);
  hint(node, text, keys);
}

// Whether a key pressed in `target` types there: a field, a list or the terminal.
function typing(target) {
  return Boolean(target.closest?.('input, textarea, select, [contenteditable], .xterm'));
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(name, text, onClick) {
  const node = element('button', 'icon');
  node.type = 'button';
  label(node, text);
  node.append(icon(name));
  node.addEventListener('click', onClick);
  return node;
}

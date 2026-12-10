// Voice in the chat: a microphone in the message field's row that dictates into it, with a
// meter of the sound it hears and the time it has listened, a control on
// each answer that reads it aloud, new answers read by themselves when the person chose
// so, and the conversation mode with the session shown, started from the popover of
// voice-start.js in the way of listening and the place chosen there, or by Talk about it for
// a selected passage (selection-talk.js), in the figure of voice-orb.js that names it the
// whole time; a tap on it or Space does what its press does, and Esc ends it. Reading stops
// when the person speaks, types or presses a key; listening stops when the mode is left, the
// session or the view changes, or the page is hidden. The logic is in voice-model.js and
// voice-talk.js, listening and speaking behind interfaces; dictation is voice-dictation.js.

import { pageStorage } from './api.js';
import { icon } from './icons.js';
import { hint } from './shortcut-keys.js';
import { Dictation } from './voice-dictation.js';
import { QUIET, Reader, engineVoices, readVoices } from './voice-model.js';
import { VoiceOrb } from './voice-orb.js';
import { VoiceStart, keepPlace, placeOf } from './voice-start.js';
import { MODES, PAUSE, Talk } from './voice-talk.js';
import { refusedView, talkView } from './voice-talk-view.js';

// Where Space and Esc are the figure's: not in a field, on a control or in a window, which
// keep their own keys.
const OWN_KEYS = 'input, textarea, select, button, a[href], summary, [contenteditable]:not([contenteditable="false"]), [role="menu"], [role="dialog"], dialog, iframe';
const DEFAULTS = {
  'kernel.voice': true,
  'kernel.voiceReadNew': false,
  'kernel.voiceRate': 1,
  'kernel.voiceBriefAnswers': true,
  'kernel.voiceListening': '',
  'kernel.voices': '{}',
  'kernel.voiceMode': 'auto',
  'kernel.voicePause': PAUSE / 1000,
  'kernel.voiceTones': true,
  'kernel.voiceProgress': true,
  'kernel.voiceProgressEvery': 45,
};

// The values the voice follows, from the settings as the kernel told them, the defaults
// until then, and the browser's language for listening while none is chosen; `chosen` are
// the voices chosen for `engine`, the one reading aloud, and `voices` every engine's; the
// note for a brief answer is the kernel's own (`spoken`), given while Brief spoken answers
// is on.
export function voiceOptions(get, browserLanguage, engine = 'browser', spoken = '') {
  const value = (key) => get(key)?.value ?? DEFAULTS[key];
  const voices = readVoices(value('kernel.voices'));
  return {
    on: value('kernel.voice'),
    readNew: value('kernel.voiceReadNew'),
    rate: value('kernel.voiceRate'),
    instruction: value('kernel.voiceBriefAnswers') ? spoken : '',
    language: value('kernel.voiceListening') || browserLanguage || 'en-US',
    chosen: engineVoices(voices, engine),
    voices,
    engine,
    mode: MODES.includes(value('kernel.voiceMode')) ? value('kernel.voiceMode') : DEFAULTS['kernel.voiceMode'],
    pause: value('kernel.voicePause'),
    tones: value('kernel.voiceTones'),
    progress: value('kernel.voiceProgress'),
    progressEvery: value('kernel.voiceProgressEvery'),
  };
}

export class VoiceView {
  // `send(id, text, instruction)` sends a message through the chat and gives the kernel's
  // answer, `stop(id)` stops the session's agent, `tones` plays the conversation's tones
  // (`play(kind)`); `scope` is the document whose keys and visibility the voice follows;
  // `storage` keeps each session's way of listening and place of the figure; `spoken()`
  // gives the kernel's note for a brief spoken answer.
  constructor({ store, listener, speaker, send, stop = async () => {}, tones = null, scope = document, language = navigator.language, later, cancel, storage = pageStorage(), spoken = () => '' }) {
    this.spoken = spoken;
    this.store = store;
    this.tones = tones;
    this.storage = storage;
    this.listener = listener;
    this.speaker = speaker;
    this.scope = scope;
    this.browserLanguage = language;
    this.session = null;
    this.visible = false;
    this.fresh = null;
    this.worked = false;
    this.quiet = null;
    this.auto = null;
    this.problem = null;
    this.retry = null;
    this.watchers = new Set();
    this.later = later ?? ((run, delay) => setTimeout(run, delay));
    this.cancel = cancel ?? ((timer) => clearTimeout(timer));
    this.dictation = new Dictation({ listener, language: () => this.options().language, later: this.later, changed: () => this.draw() });
    const options = () => {
      const { rate, chosen, language: listening } = this.options();
      return { rate, chosen, fallback: listening };
    };
    this.reader = new Reader({ speaker, options });
    this.reader.onChange(() => { this.drawReading(); this.drawTalk(); });
    this.talk = new Talk({
      listener,
      reader: this.reader,
      send,
      stop,
      tone: (kind) => this.options().tones && this.tones?.play(kind),
      options: () => this.options(),
      later: this.later,
      cancel: this.cancel,
      onChange: () => {
        this.drawTalk();
        for (const watcher of this.watchers) watcher(this.talk);
      },
    });
    scope.addEventListener('keydown', (event) => this.key(event), true);
    scope.addEventListener('visibilitychange', () => scope.hidden && this.quietDown());
    store.onChange(() => this.settingsChanged());
  }

  options() {
    return voiceOptions((key) => this.store.get(key), this.browserLanguage, this.speaker.engine, this.spoken());
  }

  // The session's notes the conversation may read (Talk's `notes`).
  useNotes(notes) {
    this.talk.notes = notes;
  }

  // Put the controls into the chat: the conversation mode and the microphone at the end of
  // the message field's `tools`, a problem's note in `foot` before the field, and the
  // mode's orb floating in `foot`.
  attach({ tools, box, foot, before }) {
    this.box = box;
    this.mic = button('mic', 'Dictate', () => this.toggleDictation());
    this.mic.classList.add('voice-mic');
    this.talkButton = button('talk', 'Talk to this session', () => this.offerTalk());
    this.talkButton.classList.add('voice-talk-button');
    tools.append(this.talkButton, this.mic, this.dictation.node);
    this.note = element('p', 'voice-note');
    this.note.setAttribute('role', 'alert');
    foot.insertBefore(this.note, before);
    this.orb = new VoiceOrb({
      foot,
      compose: before,
      press: () => (this.refused() ? this.tryAgain() : this.talk.press()),
      mute: (muted) => this.talk.mute(muted),
      leave: () => (this.refused() ? this.dismiss() : this.talk.leave()),
      retry: () => this.tryAgain(),
      moved: (spot) => this.talk.on && keepPlace(this.storage, this.talk.session.id, { spot }),
    });
    this.start = new VoiceStart({
      anchor: this.talkButton,
      start: (place, mode) => {
        if (this.session !== null) keepPlace(this.storage, this.session.id, { place, mode });
        if (this.startTalk()) this.orb.orb.focus({ preventScroll: true });
      },
    });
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
      this.start?.close(false);
      this.stopDictation();
      this.talk.leave();
      this.problem = null;
      this.retry = null;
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
    if (!this.options().progress) this.talk.endProgress();
    if (!this.readsNew()) {
      this.cancel(this.quiet);
      this.quiet = null;
      this.fresh = null;
      this.worked = false;
      if (this.auto !== null && this.reader.key === this.auto) this.reader.stop();
    }
    if (!this.offers().listen) {
      this.start?.close(false);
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

  // The talk button: it ends the conversation under way, else offers to start one with the
  // way of listening and the place of its figure to choose, the ones kept chosen.
  offerTalk() {
    if (this.talk.on) {
      this.talk.leave();
      return;
    }
    if (this.start.open) this.start.close();
    else if (this.canTalk()) this.start.show(this.session.name, this.kept());
  }

  // The way of listening and the place kept for the session shown, the way of listening of
  // the settings while none was chosen for it, and the pause of Auto.
  kept() {
    const { mode, pause } = this.options();
    const kept = placeOf(this.storage, this.session.id);
    return { ...kept, mode: kept.mode ?? mode, pause };
  }

  // The talk key: it ends the conversation under way, else starts one as kept.
  toggleTalk() {
    if (this.talk.on) this.talk.leave();
    else this.startTalk();
  }

  canTalk() {
    return this.session !== null && this.visible && this.session.state !== 'ended';
  }

  startTalk() {
    this.start?.close(false);
    if (!this.canTalk()) return false;
    this.stopDictation();
    this.reader.stop();
    this.problem = null;
    this.retry = null;
    const kept = this.kept();
    this.orb?.put(kept);
    this.talk.start(this.session, kept.mode);
    return this.talk.on;
  }

  // Talk about `text`, a passage the person selected (`source` naming where it comes from,
  // or null for the chat): the conversation starts as kept when it is not on, listens at
  // once, and its next turn carries the passage as its quote. False where it cannot listen.
  talkAbout(text, source = null) {
    if (!this.offers().listen || !this.canTalk()) return false;
    if (!this.talk.on) this.startTalk();
    this.talk.about(text, source);
    return this.talk.on;
  }

  // Be told each step of the conversation; the answer stops it.
  watchTalk(watcher) {
    this.watchers.add(watcher);
    return () => this.watchers.delete(watcher);
  }

  // Say `problem` in the figure in place of the conversation, which listens no more, with
  // Try again, which calls `retry`; its end button or Esc puts it away.
  say(problem, retry) {
    this.talk.error = null;
    this.problem = problem;
    this.retry = { problem, run: retry };
    this.drawTalk();
  }

  refused() {
    return !this.talk.on && this.retry !== null && this.problem === this.retry.problem;
  }

  tryAgain() {
    const { run } = this.retry ?? {};
    this.dismiss();
    run?.();
  }

  dismiss() {
    this.problem = null;
    this.retry = null;
    this.drawTalk();
  }

  // A key: Space and Esc on the page or the figure are the conversation's, a tap on the
  // figure and its end; Esc puts away a refusal the figure says the same way; any other key
  // stops a reading, but on the figure's own controls.
  key(event) {
    const { target } = event;
    const figure = this.orb !== undefined && this.orb.group.contains(target);
    const refused = this.refused();
    if ((this.talk.on || refused) && !event.altKey && !event.ctrlKey && !event.metaKey && !event.isComposing) {
      const free = !(target instanceof Element) || target.closest(OWN_KEYS) === null;
      if (event.code === 'Escape' && (free || figure)) {
        event.preventDefault();
        if (refused) this.dismiss();
        else this.talk.leave();
        return;
      }
      if (event.code === 'Space' && free && !event.repeat && !refused) {
        event.preventDefault();
        this.talk.press();
        return;
      }
    }
    if (!figure) this.hush();
  }

  // Dictate into the box (voice-dictation.js), or stop dictating.
  toggleDictation() {
    if (this.dictation.on) {
      this.stopDictation(true);
      return;
    }
    if (this.session === null || !this.offers().listen || this.box.disabled) return;
    this.reader.stop();
    this.problem = null;
    this.dictation.start(this.box, (problem) => {
      this.problem = problem;
      this.draw();
    });
    this.draw();
  }

  // Stop dictating; with `finish`, what was said up to now still arrives when the engine
  // writes recordings down.
  stopDictation(finish = false) {
    if (this.dictation.stop(finish)) this.draw();
  }

  // The person typed in the box: reading stops, and so does dictation, whose words would
  // otherwise overwrite theirs, without the words still being written down.
  typed() {
    this.hush();
    this.stopDictation(false);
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
    this.mic.classList.toggle('on', this.dictation.on);
    this.dictation.node.hidden = !this.dictation.on;
    this.mic.setAttribute('aria-pressed', String(this.dictation.on));
    label(this.mic, this.dictation.on ? 'Stop dictating' : 'Dictate', 'dictate');
    this.talkButton.hidden = !listen || !read;
    this.talkButton.disabled = !usable;
    for (const node of this.box.closest('.chat-view')?.querySelectorAll('.voice-read') ?? []) node.hidden = !read;
    this.drawTalk();
    this.drawReading();
  }

  drawTalk() {
    if (this.orb === undefined) return;
    const refused = this.refused();
    const view = refused ? refusedView(this.session?.name ?? '', this.problem) : talkView(this.talk);
    const on = this.talk.on;
    this.orb.draw(view, on || refused);
    const problem = view.error ?? this.problem;
    this.note.hidden = problem === null || refused;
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

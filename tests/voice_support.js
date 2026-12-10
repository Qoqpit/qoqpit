// For the voice's unit tests: stand-ins for listening and speaking, which the test drives
// by hand, and a clock whose time the test moves.

import { Reader } from '/voice-model.js';
import { Talk } from '/voice-talk.js';

export function standInListener({ available = true, reason = null } = {}) {
  const listener = {
    available,
    reason,
    starts: [],
    get current() {
      return listener.starts.at(-1) ?? null;
    },
    start(options) {
      const handle = { options, stopped: false, stop: () => { handle.stopped = true; } };
      listener.starts.push(handle);
      return handle;
    },
    partial: (text, handle = listener.current) => handle.options.onPartial(text),
    phrase: (text, handle = listener.current) => handle.options.onPhrase(text),
    end: (error = null, handle = listener.current) => handle.options.onEnd(error),
    opened: (handle = listener.current) => handle.options.onStart?.(),
  };
  return listener;
}

export const VOICES = [
  { id: 'en-online', name: 'Online English', language: 'en-US', local: false, isDefault: false },
  { id: 'en-1', name: 'Samantha', language: 'en-US', local: true, isDefault: true },
  { id: 'pl-1', name: 'Zosia', language: 'pl-PL', local: true, isDefault: false },
  { id: 'pl-2', name: 'Krzysztof', language: 'pl-PL', local: true, isDefault: false },
];

export function standInSpeaker(voices = VOICES) {
  const speaker = {
    available: true,
    utterances: [],
    get current() {
      return speaker.utterances.at(-1) ?? null;
    },
    voices: () => voices,
    onVoices: () => {},
    utter(text, options) {
      const utterance = { text, ...options, stopped: false, stop: () => { utterance.stopped = true; } };
      speaker.utterances.push(utterance);
      return utterance;
    },
    // The current utterance is read to its end, and each one after it too.
    finish() {
      while (speaker.current !== null && !speaker.current.stopped && !speaker.current.done) {
        const utterance = speaker.current;
        utterance.done = true;
        utterance.onEnd();
      }
    },
  };
  return speaker;
}

export function fakeClock() {
  let now = 0;
  let next = 1;
  const timers = new Map();
  return {
    later: (run, delay) => {
      const id = next++;
      timers.set(id, { run, at: now + delay });
      return id;
    },
    cancel: (id) => timers.delete(id),
    async advance(ms) {
      const end = now + ms;
      for (;;) {
        const due = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (due === undefined) break;
        timers.delete(due[0]);
        now = due[1].at;
        due[1].run();
        await new Promise((resolve) => setTimeout(resolve, 0));
      }
      now = end;
    },
    get pending() {
      return timers.size;
    },
  };
}

export const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

// The conversation mode with session `a`, its stand-ins and clock, and the conversation's
// changes and the session's states to give it, as the chat and the session list give them.
// `settings` holds the way of listening and the pause in seconds, which the test may change;
// `tones` and `stops` record the tones played and the agents stopped.
export function talking(fields = {}) {
  const listener = fields.listener ?? standInListener();
  const speaker = standInSpeaker();
  const clock = fakeClock();
  const reader = new Reader({ speaker, options: () => ({ rate: 1.25, chosen: {}, fallback: 'en' }) });
  const sends = [];
  const send = fields.send ?? (async (id, text, instruction) => {
    sends.push({ id, text, instruction });
    return { delivery: 'delivered', event: { id: `sent-${sends.length}` } };
  });
  const settings = {
    mode: fields.mode,
    pause: fields.pause,
    language: fields.language ?? 'pl-PL',
    progress: fields.progress,
    progressEvery: fields.progressEvery,
  };
  const tones = [];
  const stops = [];
  const talk = new Talk({
    listener,
    reader,
    send: (...args) => send(...args, sends),
    stop: async (id) => { stops.push(id); },
    tone: (kind) => tones.push(kind),
    options: () => ({ ...settings, instruction: fields.instruction ?? 'Be brief.' }),
    later: clock.later,
    cancel: clock.cancel,
  });
  const message = (id, kind, text) => ({ id, kind: 'message', sender: { kind }, waiting: false, text });
  const taken = (n, text) => talk.changed({ session: 'a', event: message(`p${n}`, 'person', text), replaces: `sent-${n}` });
  const answered = (n, text) => talk.changed({ session: 'a', event: message(`r${n}`, 'agent', text) });
  const tool = (n, name = 'Bash') => talk.changed({ session: 'a',
    event: { id: `t${n}`, kind: 'tool', sender: { kind: 'agent' }, waiting: false, tool: name, text: '{}' } });
  const state = (value, work = null) => talk.stateChanged({ id: 'a', name: 'Session a', state: value, work });
  return { listener, speaker, clock, reader, sends, talk, taken, answered, tool, state, settings, tones, stops };
}

// The settings as the kernel told them, changed by the test: `set(key, value)` tells the
// voice as a kernel event would.
export function standInStore(values = {}) {
  const settings = new Map(Object.entries(values).map(([key, value]) => [key, { key, value }]));
  const handlers = [];
  return {
    get: (key) => settings.get(key) ?? null,
    onChange: (handler) => handlers.push(handler),
    set(key, value) {
      settings.set(key, { key, value });
      for (const handler of handlers) handler(key);
    },
  };
}

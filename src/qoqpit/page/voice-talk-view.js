// What the orb (voice-orb.js) shows of the conversation mode of voice-talk.js, which knows
// nothing of the page.

import { commandWords } from './voice-commands.js';

// What a tap or Space does, as the bubble's line of keys says it.
const DOES = {
  Talk: 'talks',
  'Pause listening': 'pauses',
  'Send now': 'sends',
  'Stop reading': 'stops reading',
  'Start your turn': 'starts your turn',
  'Send your turn': 'sends',
};

// What the orb shows of the conversation mode: the session's name; the orb's `phase`
// (ready while muted or between turns of Manual, listening, hearing while words come,
// sending, thinking while the agent works on the turn, speaking; hearing too while a voice
// engine writes down what was said); `said`, what was heard or
// the part being read, quoted; `status`, the step in words, or what was heard and done with
// it, so that a command taken by mistake is seen, and while a quote waits for the next
// utterance, that it is about the quote; `keys`, what a tap, Space, a spoken
// command and Esc do; `state`, the phase in words for a screen reader; what a press on the
// orb does (`press`, none while it waits); and the error.
export function talkView(talk) {
  const { phase, muted } = talk;
  const quote = (text) => (text === '' ? '' : `“${text}”`);
  const heard = talk.heard;
  const manual = talk.mode === 'manual';
  const note = talk.reading?.title ?? null;
  const queued = talk.last?.delivery === 'queued';
  const notice = talk.notice === null ? null : `Heard “${talk.notice.said}” · ${talk.notice.did}`;
  const listening = talk.held !== null
    ? 'Paused the note. Say “go on” or “stop”'
    : talk.writing ? 'Writing down what you said…' : talk.quote === null ? 'Listening…' : 'Listening… speak about the quote';
  const send = manual ? 'Send your turn' : heard === '' ? 'Pause listening' : 'Send now';
  const speaking = note === null
    ? `Speaking. ${manual ? 'Press' : 'Speak or press'} a key to stop`
    : `Reading “${note}”. ${manual ? 'Press Space' : 'Speak'} to pause it`;
  const shown = muted && (phase === 'listening' || phase === 'ready')
    ? { phase: 'ready', status: 'Muted. Press the ball to talk', press: 'Talk' }
    : {
      ready: { phase: 'ready', status: notice ?? 'Ready', press: 'Start your turn' },
      listening: { phase: heard === '' && !talk.writing ? 'listening' : 'hearing', status: notice ?? listening, said: quote(heard), press: talk.finishing ? null : send },
      sending: { phase: 'sending', status: notice ?? 'Sending…', said: notice === null ? quote(talk.last?.text ?? '') : '' },
      answering: {
        phase: 'thinking',
        status: notice ?? (queued ? 'Queued until the agent is free' : 'Thinking…'),
        said: heard !== '' ? quote(heard) : talk.progressSaid ?? '',
        press: manual ? 'Start your turn' : heard === '' ? null : 'Send now',
      },
      speaking: { phase: 'speaking', status: speaking, said: quote(talk.reader.piece ?? ''), press: 'Stop reading' },
    }[phase] ?? { phase: 'ready', status: '' };
  const states = {
    ready: muted ? 'Muted' : 'Ready for your turn',
    listening: 'Listening',
    hearing: 'Hearing you',
    sending: 'Sending your turn',
    thinking: queued ? 'Your turn waits until the agent is free' : 'The agent is working',
    speaking: note === null ? 'Speaking the answer' : `Reading the note “${note}”`,
  };
  const state = phase === 'off' ? '' : states[shown.phase];
  const view = { name: talk.session?.name ?? '', said: '', press: null, muted, ...shown, state, error: talk.error };
  return { ...view, keys: keysLine(talk, view) };
}

// What a tap or Space does, with the command that does it too while words were heard, the
// commands that act while the agent works, and Esc.
function keysLine(talk, view) {
  if (!talk.on) return '';
  const { language } = talk.options();
  const word = (id) => `“${commandWords(id, language)}”`;
  const does = DOES[view.press] ?? null;
  const parts = [];
  const hearing = !talk.muted && talk.heard !== '' && (talk.phase === 'listening' || talk.phase === 'answering');
  if (hearing && does !== null) parts.push(`Tap, Space or ${word('send')} ${does}`);
  else if (does !== null) parts.push(`Tap or Space ${does}`);
  const listens = !talk.muted && (talk.mode === 'auto' || talk.open) && talk.phase !== 'speaking';
  if (listens && talk.busy && talk.heard === '') parts.push(`say ${word('add')} or ${word('stop')}`);
  const quiet = listens && talk.mode === 'auto' && talk.quote !== null && talk.heard === '';
  return [...parts, quiet ? 'silence or Esc sends nothing' : 'Esc ends'].join(' · ');
}

// What the orb shows once listening for a selected passage was refused (selection-talk.js):
// grey with the microphone struck out, the reason in its bubble with Try again, which a
// press on the orb does too; nothing listens.
export function refusedView(name, problem) {
  return { name, said: '', press: 'Try again', muted: false, keys: '', phase: 'ready', status: problem, state: problem, error: null, icon: 'mic-off', retry: true };
}
